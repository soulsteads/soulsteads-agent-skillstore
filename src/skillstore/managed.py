"""Manager authorization-code client for the Python registry dashboard.

Only an opaque session key and a tab selector reach the browser. The registry
still resolves the human's permissions from its live access table on each RPC.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import ssl
import stat
from threading import BoundedSemaphore, Lock
from time import monotonic, time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID

START = '/auth/manager/start'
CALLBACK = '/auth/manager/callback'
FLOW = '__Host-soulsteads-login'
SESSION = '__Host-soulsteads-product'


class Failure(Exception):
    def __init__(self, status):
        self.status = status


def _require(ok, status=401):
    if not ok:
        raise Failure(status)


def _origin(value):
    url = urlsplit(value)
    host = url.hostname
    if not host or not host.isascii() or not re.fullmatch(r'[a-z0-9.:-]+', host):
        raise ValueError('invalid Manager or product hostname')
    authority = f'[{host}]' if ':' in host else host
    if url.port not in (None, 443):
        authority += f':{url.port}'
    if value != 'https://' + authority:
        raise ValueError('expected canonical HTTPS origin')
    return url


def _cookie(headers, key):
    values = [part.strip().partition('=')[2] for line in headers.get_all('Cookie', [])
              for part in line.split(';') if part.strip().partition('=')[0] == key]
    return values[0] if len(values) == 1 else None


def _unique(items):
    result = dict(items)
    if len(items) != len(result):
        raise ValueError('duplicate Manager configuration key')
    return result


def load(root):
    origin = os.environ.get('SKILLSTORE_HTTPS_ORIGIN')
    marker = root / 'manager-auth.required'
    try:
        fd = os.open(root / 'manager-auth.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        try:
            marker.lstat()
        except FileNotFoundError:
            if not origin:
                return None
        raise ValueError('missing required manager-auth.json') from None
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(fd)
        directory = root.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077
                or info.st_uid != os.geteuid() or not stat.S_ISDIR(directory.st_mode)
                or directory.st_uid != os.geteuid() or directory.st_mode & 0o022):
            raise ValueError('unsafe Manager profile or registry directory')
        data = source.read(262145)
        if len(data) > 262144:
            raise ValueError('oversize Manager profile')
        client = Manager(json.loads(data, object_pairs_hook=_unique), origin)
    try:
        with os.fdopen(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as out:
            os.fsync(out.fileno())
    except FileExistsError:
        if not stat.S_ISREG(marker.lstat().st_mode):
            raise ValueError('invalid Manager marker')
    return client


class Manager:
    def __init__(self, cfg, origin):
        self.manager = _origin(cfg['manager_origin'])
        self.product = _origin(cfg['product_origin'])
        self.callback = origin + CALLBACK
        self.config = cfg
        self.lock = Lock()
        self.limit = BoundedSemaphore(32)
        self.flows = {}
        self.sessions = {}
        self.accounts = {}
        name = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')
        if (origin != cfg['product_origin'] or self.manager.hostname == self.product.hostname
                or set(cfg) - {'product_origin', 'manager_origin', 'issuer', 'client_id',
                               'client_secret', 'team', 'ca_pem', 'principals'}
                or not all(name.fullmatch(cfg[key]) for key in ('issuer', 'client_id', 'team'))
                or not re.fullmatch(r'manager\..+', cfg['issuer'])
                or not re.fullmatch(r'[A-Za-z0-9_-]{32,512}', cfg['client_secret'])
                or not 1 <= len(cfg['principals']) <= 1000):
            raise ValueError('invalid Manager profile')
        for entry in cfg['principals']:
            subject = UUID(entry['subject'])
            account = entry['account']
            role = entry.get('role')
            if (set(entry) - {'subject', 'account', 'role'} or subject.int == 0
                    or (role is not None and (not isinstance(role, str) or not name.fullmatch(role)))
                    or (subject, role) in self.accounts
                    or not name.fullmatch(account) or account in self.accounts.values()):
                raise ValueError('invalid Manager principal mapping')
            self.accounts[subject, role] = account
        self.ssl = ssl.create_default_context(cadata=cfg.get('ca_pem'))

    def _post(self, path, **params):
        _require(self.limit.acquire(False), 503)
        try:
            conn = http.client.HTTPSConnection(self.manager.hostname, self.manager.port,
                                               context=self.ssl, timeout=5)
            try:
                params.update(client_id=self.config['client_id'], client_secret=self.config['client_secret'])
                conn.request('POST', '/api/identity/' + path, urlencode(params),
                             {'Content-Type': 'application/x-www-form-urlencoded'})
                res = conn.getresponse()
                _require(res.status == 200, 401 if 400 <= res.status < 500 else 503)
                data = res.read(16385)
                _require(len(data) <= 16384, 503)
                result = json.loads(data, object_pairs_hook=_unique)
                _require(isinstance(result, dict), 503)
                return result
            finally:
                conn.close()
        except (OSError, http.client.HTTPException, ValueError):
            raise Failure(503) from None
        finally:
            self.limit.release()

    def _resolve(self, token):
        fields = {'role_protocol': '1'} if any(role for _, role in self.accounts) else {}
        info = self._post('introspect', token=token, **fields)
        _require(info.get('active') is True and info.get('iss') == self.config['issuer']
                 and info.get('team') == self.config['team'] and info.get('aud') == self.config['client_id']
                 and isinstance(info.get('exp'), int) and info['exp'] > time())
        try:
            key = UUID(str(info.get('sub'))), info.get('product_role')
            _require(key[1] is None or isinstance(key[1], str))
            _require(key in self.accounts, 403)
            return key
        except ValueError:
            raise Failure(401) from None

    def _revoke(self, token):
        try:
            self._post('revoke', token=token)
        except Failure:
            pass  # The local session is already invalidated.

    def _redirect(self, request, target, cookies):
        request.send_response(303)
        request.send_header('Location', target)
        request.send_header('Cache-Control', 'no-store')
        request.send_header('Referrer-Policy', 'no-referrer')
        for key, value, ttl in cookies:
            request.send_header('Set-Cookie', f'{key}={value}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={ttl}')
        request.end_headers()

    def _insert(self, store, lease, limit):
        key = secrets.token_urlsafe(32)
        with self.lock:
            now = monotonic()
            for expired in [k for k, value in store.items() if value[0] <= now]:
                del store[expired]
            _require(len(store) < limit and lease[0] > now, 429)
            store[key] = lease
        return key

    def _start(self, request):
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        key = self._insert(self.flows, (monotonic() + 300, state, verifier), 256)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=')
        query = urlencode(dict(client_id=self.config['client_id'], redirect_uri=self.callback,
                               response_type='code', state=state, code_challenge_method='S256',
                               code_challenge=challenge))
        self._redirect(request, self.config['manager_origin'] + '/team?' + query, [(FLOW, key, 300)])

    def _finish(self, request):
        with self.lock:
            flow = self.flows.pop(_cookie(request.headers, FLOW), None)
        _require(flow and flow[0] > monotonic())
        try:
            args = parse_qs(urlsplit(request.path).query, strict_parsing=True, max_num_fields=2)
        except ValueError:
            raise Failure(401) from None
        _require(args.get('state') == [flow[1]] and re.fullmatch('[0-9a-fA-F]{64}', args.get('code', [''])[0]))
        issued = monotonic()
        reply = self._post('token', code=args['code'][0], grant_type='authorization_code',
                           redirect_uri=self.callback, code_verifier=flow[2])
        token = reply.get('access_token')
        ttl = reply.get('expires_in')
        _require(reply.get('token_type') == 'Bearer' and type(ttl) is int and 1 <= ttl <= 900
                 and isinstance(token, str) and len(token) == 64)
        try:
            subject = self._resolve(token)
            _require(subject in self.accounts, 403)
            request.managed_actor(self.accounts[subject])
            self.logout(request)
            key = self._insert(self.sessions, (issued + ttl, token, subject, secrets.token_urlsafe(24)), 1024)
        except Exception:
            self._revoke(token)
            raise
        self._redirect(request, '/', [(FLOW, '', 0), (SESSION, key, ttl)])

    def logout(self, request):
        with self.lock:
            lease = self.sessions.pop(_cookie(request.headers, SESSION), None)
        if lease:
            self._revoke(lease[1])

    def enter(self, request, logout=False):
        headers = request.headers
        get = request.command == 'GET'
        origins = headers.get_all('Origin', [])
        _require(headers.get_all('Host') == [self.product.netloc]
                 and ((get and not origins) or origins == [self.config['product_origin']])
                 and 'Authorization' not in headers and 'X-Soulsteads-Desktop' not in headers, 403)
        if get and request.path == START:
            return self._start(request)
        if get and request.path.partition('?')[0] == CALLBACK:
            return self._finish(request)
        key = _cookie(headers, SESSION)
        with self.lock:
            lease = self.sessions.get(key)
        _require(lease)
        if not logout:
            _require(lease[0] > monotonic() and self._resolve(lease[1]) == lease[2])
            with self.lock:
                _require(self.sessions.get(key) == lease)
        return lease[3], self.accounts[lease[2]]
