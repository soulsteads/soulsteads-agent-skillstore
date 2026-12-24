"""Synthetic fixtures exercise the stable CLI's actual listeners, never Vault."""

import base64
import http.client
import json
import os
import re
import selectors
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from skillstore import manager_launch, package
from skillstore.agent_library import AgentLibrary
from skillstore.server import add_token, make_server, revoke_tokens
from skillstore.store import LocalStore, make_actor

ORIGIN = 'SOULSTEADS_SKILLSTORE_DASHBOARD_MANAGER_ORIGIN'
SOCKET = 'SOULSTEADS_SKILLSTORE_DASHBOARD_LAUNCH_SOCKET'
ISSUE = '/login/manager/issue'
REDEEM = '/login/manager/redeem'
MANAGER = 'http://127.0.0.1:23456'
SESSION = '/login/manager/session/'
pytestmark = pytest.mark.skipif(not hasattr(socket, 'SO_PEERCRED'), reason='Linux peer credentials')


@pytest.fixture
def registry(tmp_path):
    return LocalStore.init(tmp_path / 'registry', ['reviewer'])


@pytest.fixture
def launch_path():
    # Keep the Linux sockaddr_un path short even for long pytest node IDs.
    with tempfile.TemporaryDirectory(prefix='ss', dir=Path(tempfile.gettempdir()).resolve()) as root:
        yield Path(root) / 's'


def command(registry, host='127.0.0.1', private=True):
    return [sys.executable, '-B', '-m', 'skillstore', '--store', str(registry.root),
            'serve', '--port', '0', '--host', host, *(['--private-read'] if private else [])]


def launch_env(config):
    return {**{k: v for k, v in os.environ.items() if k not in (ORIGIN, SOCKET)}, **config}


@contextmanager
def serve(registry, config, *, private=True, extra_args=()):
    with subprocess.Popen(command(registry, private=private) + list(extra_args), env=launch_env(config),
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True) as process:
        try:
            assert process.stderr is not None
            with selectors.DefaultSelector() as selector:
                selector.register(process.stderr, selectors.EVENT_READ)
                assert selector.select(5), 'Skillstore did not announce the listener'
                line = process.stderr.readline().strip()
            address = re.fullmatch(r'skillstore serving .* on http://(127\.0\.0\.1:[0-9]+)', line)
            assert address, line
            yield address.group(1), process
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, authority, path):
        super().__init__(authority, timeout=3)
        self.path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def request(authority, route, *, body=None, headers=None, path=None, method='POST'):
    conn = UnixHTTP(authority, path) if path is not None else http.client.HTTPConnection(authority, timeout=3)
    try:
        conn.request(method, route, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.headers, response.read()
    finally:
        conn.close()


def issue(authority, launch_path, key):
    status, headers, body = request(authority, ISSUE, path=launch_path, headers={'Authorization': 'Bearer ' + key})
    assert status == 200
    assert headers['Cache-Control'] == 'no-store'
    assert headers['Content-Type'] == 'application/json'
    result = json.loads(body)
    assert set(result) == {'ticket'} and re.fullmatch('[A-Za-z0-9_-]{43}', result['ticket'])
    assert key.encode() not in body and len(body) <= 56
    return result['ticket']


def test_issues_ticket_only_over_private_unix_socket(registry, launch_path):
    key = add_token(registry.root, 'reviewer')
    with serve(registry, {ORIGIN: MANAGER, SOCKET: str(launch_path)}) as (authority, process):
        mode = launch_path.lstat().st_mode
        assert stat.S_ISSOCK(mode) and stat.S_IMODE(mode) == 0o600
        assert launch_path.stat().st_uid == os.geteuid()
        assert request(authority, ISSUE, headers={'Authorization': 'Bearer ' + key})[0] == 404
        ticket = issue(authority, launch_path, key)
        for headers in ({'Origin': MANAGER}, {'Host': 'localhost'}, {'Host': '127.0.0.1'}):
            status, resp, body = request(authority, ISSUE, path=launch_path,
                                         headers={'Authorization': 'Bearer ' + key, **headers})
            assert status == 403 and not resp.get('Set-Cookie') and key.encode() not in body
        assert request(authority, ISSUE, path=launch_path,
                       headers={'Authorization': 'Bearer ' + key, 'Content-Length': '1'})[0] == 400
        assert request(authority, ISSUE, path=launch_path,
                       headers={'Authorization': 'Bearer sks_invalid'})[0] == 401
        process.terminate()
        _, logs = process.communicate(timeout=5)
        assert key not in logs and ticket not in logs


def redeem(authority, ticket, origin=MANAGER, *, content_type='application/x-www-form-urlencoded'):
    return request(authority, REDEEM, body='ticket=' + ticket,
                   headers={'Origin': origin, 'Content-Type': content_type})


def session_request(authority, action, cookie='', selector=None, rpc=None, *, origin=None):
    headers = {'Origin': origin or 'http://' + authority, 'Content-Type': 'application/json'}
    if cookie:
        headers['Cookie'] = cookie
    if selector:
        headers['X-Skillstore-Session'] = selector
    return request(authority, SESSION + action, body=json.dumps(rpc or {}), headers=headers)


def connect(authority, cookie, ticket):
    status, _, body = session_request(authority, 'connect', cookie, rpc={'ticket': ticket})
    assert status == 200
    return json.loads(body)['session']


def browser_rpc(authority, cookie, selector, method, **params):
    status, _, body = session_request(authority, 'rpc', cookie, selector, {'method': method, 'params': params})
    return status, json.loads(body)


def test_redeems_once_and_dispatches_as_the_original_actor(registry, launch_path):
    key = add_token(registry.root, 'reviewer')
    contents = {'SKILL.md': (b'---\nname: fixture\ndescription: Fixture skill.\n---\n', False)}
    registry.submit(package.pack(contents), '1.0.0', make_actor('author'), {})
    with serve(registry, {ORIGIN: MANAGER, SOCKET: str(launch_path)}) as (authority, _):
        ticket = issue(authority, launch_path, key)
        for args, expected in [({'origin': 'http://127.0.0.1:45679'}, 403),
                               ({'content_type': 'application/json'}, 415)]:
            status, headers, _ = redeem(authority, ticket, **args)
            assert status == expected and 'Set-Cookie' not in headers
            if expected == 403:
                assert 'Access-Control-Allow-Origin' not in headers
        status, headers, body = redeem(authority, ticket)
        assert status == 204 and body == b''
        assert headers['Access-Control-Allow-Origin'] == MANAGER
        assert headers['Access-Control-Allow-Credentials'] == 'true'
        assert headers['Vary'] == 'Origin' and headers['Cache-Control'] == 'no-store'
        cookie, *attrs = headers['Set-Cookie'].split('; ')
        assert {'HttpOnly', 'SameSite=Strict', 'Secure', 'Path=/login/manager/'} <= set(attrs)
        assert key not in cookie and ticket not in cookie
        assert redeem(authority, ticket)[0] == 401
        selector = connect(authority, cookie, ticket)
        assert browser_rpc(authority, cookie, selector, 'tracked_access') == (
            200, {'ok': True, 'result': {'own': False, 'operate': False, 'review': True}})
        assert browser_rpc(authority, cookie, selector, 'tracked_owners')[0] == 403
        assert browser_rpc(authority, cookie, selector, 'review', name='fixture', version='1.0.0',
                           decision='approve')[0] == 200
        assert registry.release('fixture', '1.0.0')['review']['reviewer'] == 'reviewer'
        assert session_request(authority, 'rpc', cookie, origin=MANAGER)[0] == 403
        assert session_request(authority, 'rpc', cookie)[0] == 401
        assert request(authority, '/v1/rpc', headers={'Cookie': cookie},
                       body=json.dumps({'method': 'info'}))[0] == 403
        assert session_request(authority, 'logout', cookie, selector)[0] == 204
        assert browser_rpc(authority, cookie, selector, 'info')[0] == 401


@contextmanager
def manager_page():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(b'<!doctype html><title>Synthetic Manager</title>')

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1})
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            worker.join()


def test_manager_browser_opens_working_panes_without_the_key(registry, launch_path):
    api = pytest.importorskip('playwright.sync_api')
    contents = {'SKILL.md': (b'---\nname: browser-fixture\ndescription: Local sample.\n---\n', False)}
    registry.submit(package.pack(contents), '1.0.0', make_actor('author'), {})
    registry.review('browser-fixture', '1.0.0', 'approve', make_actor('reviewer'))
    library = AgentLibrary(registry, {**make_actor('browser-agent', 'agent'), 'authenticated': True})
    library.tracked_save(base64.b64encode(package.pack(contents)).decode('ascii'), 0)
    library.tracked_submit('browser-fixture', 1, '2.0.0')
    key = add_token(registry.root, 'reviewer', tracked_operator=True)
    with (manager_page() as manager, serve(registry, {ORIGIN: manager, SOCKET: str(launch_path)}) as (authority, _),
          api.sync_playwright() as pw):
        url = 'http://' + authority
        browser = pw.chromium.launch(executable_path=os.getenv('SKILLSTORE_TEST_CHROMIUM'))
        try:
            context = browser.new_context()
            page = context.new_page()
            traffic = []
            context.on('request', lambda r: traffic.append((r.url, r.headers, r.post_data)))
            page.goto(manager)
            ticket = issue(authority, launch_path, key)
            assert page.evaluate('''async ([target, ticket]) => {
              const response = await fetch(target, {method: 'POST', credentials: 'include',
                body: new URLSearchParams({ticket}), cache: 'no-store', redirect: 'error',
                referrerPolicy: 'no-referrer'});
              return response.status;
            }''', [url + REDEEM, ticket]) == 204
            page.goto(url + '/#manager-launch=' + ticket)
            api.expect(page.get_by_role('heading', name='browser-fixture')).to_be_visible()
            api.expect(page.get_by_role('button', name='Agent skills')).to_be_visible()
            api.expect(page.locator('#browser-operator')).to_be_hidden()
            page.get_by_role('button', name='Skill review').click()
            api.expect(page.get_by_role('heading', name='browser-fixture 2.0.0')).to_be_visible()
            page.get_by_role('button', name='Open agent review').click()
            dialog = page.get_by_role('dialog')
            approval = dialog.locator('details').filter(has=page.locator('summary', has_text='Approve and publish globally'))
            approval.locator('summary').click()
            approval.get_by_role('checkbox', name='Confirm this registry change').check()
            approval.get_by_role('button', name='Approve and publish globally').click()
            api.expect(page.get_by_text('Review decision recorded.', exact=True)).to_be_visible()
            assert registry.release('browser-fixture', '2.0.0')['review']['reviewer'] == 'reviewer'
            page.get_by_role('button', name='Administration').click()
            api.expect(page.get_by_role('heading', name='Reviewer administration')).to_be_visible()
            page.get_by_role('button', name='Proposals').click()
            api.expect(page.get_by_role('heading', name='No open proposals')).to_be_visible()
            assert key not in repr(traffic) and page.url == url + '/'
            assert all(ticket not in address for address, _, _ in traffic)
            unlaunched = context.new_page()
            unlaunched.goto(url)
            api.expect(unlaunched.get_by_role('heading', name='Connect to your registry')).to_be_visible()
            assert not unlaunched.get_by_role('button', name='Administration').is_visible()
            unlaunched.close()
            cookies = [c for c in context.cookies() if c['name'].startswith('soulsteads_skillstore_')]
            assert len(cookies) == 1 and cookies[0]['httpOnly'] and cookies[0]['secure']
            assert not context.cookies([manager + '/'])
            assert page.evaluate('''async (url) => (await fetch(url, {method: 'POST',
              headers: {'Content-Type': 'application/json'}, body: '{}'})).status''', SESSION + 'connect') == 401
            page.get_by_role('button', name='Disconnect').click()
            api.expect(page.get_by_role('heading', name='Connect to your registry')).to_be_visible()
            page.reload()
            api.expect(page.get_by_role('heading', name='Connect to your registry')).to_be_visible()
        finally:
            browser.close()


def test_graceful_sigterm_removes_owned_socket(registry, launch_path):
    with serve(registry, {ORIGIN: MANAGER, SOCKET: str(launch_path)}) as (_, process):
        assert launch_path.is_socket()
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=5) == 0
        assert not launch_path.exists()


def test_sigterm_removes_issuer_socket_while_registry_lock_is_held(registry, launch_path):
    key = add_token(registry.root, 'reader')
    with serve(registry, {ORIGIN: MANAGER, SOCKET: str(launch_path)}) as (authority, process):
        with registry._lock():
            status, _, body = request(authority, ISSUE, path=launch_path,
                                      headers={'Authorization': 'Bearer ' + key})
            assert status == 503
            assert 'ticket' not in json.loads(body)
            process.send_signal(signal.SIGTERM)
            assert process.wait(timeout=2) == 0
            assert not launch_path.exists()


def test_manager_with_same_grants_cannot_use_named_reviewer_settings(registry, launch_path):
    from skillstore.owner_enrollment import issue as issue_owner

    key = add_token(registry.root, 'reviewer', tracked_operator=True)
    directory = registry.root.parent / 'operator-enrollment'
    directory.mkdir(mode=0o700)
    issue_owner(registry, str(directory), 'reviewer', operator=True)
    before = [(registry.root / name).read_bytes() for name in ('store.json', 'audit.jsonl')]
    with serve(registry, {ORIGIN: MANAGER, SOCKET: str(launch_path)},
               extra_args=['--browser-owner-dir', str(directory)]) as (authority, _):
        ticket = issue(authority, launch_path, key)
        status, redeemed, _ = redeem(authority, ticket)
        assert status == 204
        cookie = redeemed['Set-Cookie'].split(';')[0]
        selector = connect(authority, cookie, ticket)
        assert browser_rpc(authority, cookie, selector, 'tracked_access') == (
            200, {'ok': True, 'result': {'own': False, 'review': True, 'operate': True}})
        assert browser_rpc(authority, cookie, selector, 'set_reviewers', add=['must-not-write'])[0] == 403
        assert session_request(authority, 'reviewers', cookie, selector)[0] == 404
        headers = {'Cookie': cookie, 'X-Skillstore-Session': selector,
                   'Origin': 'http://' + authority, 'Content-Type': 'application/json'}
        for body in ({}, {'action': 'add', 'reviewer': 'must-not-write', 'expected': '0' * 64}):
            assert request(authority, '/login/owner/session/reviewers', body=json.dumps(body), headers=headers)[0] == 401
    assert [(registry.root / name).read_bytes() for name in ('store.json', 'audit.jsonl')] == before


def test_explicit_unsafe_configuration_never_serves(registry, launch_path):
    options = {ORIGIN: MANAGER, SOCKET: str(launch_path)}
    for host, config in [
        ('0.0.0.0', options), ('localhost', options),
        ('127.0.0.1', {ORIGIN: MANAGER}), ('127.0.0.1', {SOCKET: str(launch_path)}),
        ('127.0.0.1', {**options, ORIGIN: 'http://127.0.0.1:023456'}),
        ('127.0.0.1', {**options, ORIGIN: 'http://127.0.0.1:80'}),
        ('127.0.0.1', {**options, ORIGIN: MANAGER + '/'}),
        ('127.0.0.1', {**options, SOCKET: 'relative.sock'}),
        ('127.0.0.1', {**options, SOCKET: str(launch_path.parent / 'd' / 's')}),
    ]:
        result = subprocess.run(command(registry, host), env=launch_env(config),
                                check=False, capture_output=True, text=True, timeout=5)
        assert result.returncode == 1 and 'skillstore serving' not in result.stderr
        assert not launch_path.exists()

    launch_path.write_text('untouched')
    result = subprocess.run(command(registry), env=launch_env(options), check=False, capture_output=True, timeout=5)
    assert result.returncode == 1 and launch_path.read_text() == 'untouched'
    launch_path.unlink()
    private = launch_path.parent / 'd'
    private.mkdir(mode=0o700)
    alias = launch_path.parent / 'a'
    alias.symlink_to(private, target_is_directory=True)
    result = subprocess.run(command(registry), env=launch_env({**options, SOCKET: str(alias / 's')}),
                            check=False, capture_output=True, timeout=5)
    assert result.returncode == 1 and not (private / 's').exists()
    launch_path.parent.chmod(0o770)
    result = subprocess.run(command(registry), env=launch_env(options), check=False, capture_output=True, timeout=5)
    assert result.returncode == 1 and not launch_path.exists()


@pytest.mark.parametrize('private', [False, True])
def test_disabled_keeps_legacy_browser_and_machine_routes(registry, launch_path, private):
    key = add_token(registry.root, 'reviewer')
    with serve(registry, {}, private=private) as (authority, _):
        assert not launch_path.exists()
        assert b'data-manager-session' not in request(authority, '/', method='GET')[2]
        assert redeem(authority, 'a' * 43)[0] == 404
        assert session_request(authority, 'connect')[0] == 404
        rpc = json.dumps({'method': 'info'})
        assert request(authority, '/v1/rpc', body=rpc)[0] == (403 if private else 200)
        assert request(authority, '/v1/rpc', body=rpc, headers={'Authorization': 'Bearer ' + key})[0] == 200


def session_cookie(authority, launch_path, key, old_cookie=None):
    ticket = issue(authority, launch_path, key)
    status, headers, _ = request(authority, REDEEM, body='ticket=' + ticket, headers={
        'Origin': MANAGER, 'Content-Type': 'application/x-www-form-urlencoded',
        **({'Cookie': old_cookie} if old_cookie else {}),
    })
    assert status == 204
    return headers['Set-Cookie'].split(';', 1)[0], ticket


def test_sessions_cannot_inherit_another_tab_or_outlive_scope_and_rotation(registry, launch_path):
    reader = add_token(registry.root, 'reader')
    reviewer = add_token(registry.root, 'reviewer')
    with serve(registry, {ORIGIN: MANAGER, SOCKET: str(launch_path)}) as (authority, _):
        outstanding = issue(authority, launch_path, reviewer)
        old, old_ticket = session_cookie(authority, launch_path, reviewer)
        stale = connect(authority, old, old_ticket)
        new, new_ticket = session_cookie(authority, launch_path, reader, old)
        live = connect(authority, new, new_ticket)
        assert browser_rpc(authority, new, stale, 'info')[0] == 401
        assert session_request(authority, 'logout', new, stale)[0] == 401
        assert browser_rpc(authority, old, stale, 'info')[0] == 401
        assert browser_rpc(authority, new, live, 'tracked_access')[1]['result']['review'] is False
        assert browser_rpc(authority, new, live, 'tracked_reviews')[0] == 403
        registry.set_reviewers(make_actor('owner'), add=['reader'])
        assert browser_rpc(authority, new, live, 'info')[0] == 401
        new, new_ticket = session_cookie(authority, launch_path, reader)
        live = connect(authority, new, new_ticket)
        assert browser_rpc(authority, new, live, 'tracked_access')[1]['result']['review'] is True
        assert revoke_tokens(registry.root, 'reviewer') == 1
        add_token(registry.root, 'reviewer')
        assert redeem(authority, outstanding)[0] == 401
        assert revoke_tokens(registry.root, 'reader') == 1
        assert browser_rpc(authority, new, live, 'info')[0] == 401


def test_manager_connect_requires_the_matching_unclaimed_launch(registry, launch_path):
    first_key = add_token(registry.root, 'reader')
    second_key = add_token(registry.root, 'reviewer')
    with serve(registry, {ORIGIN: MANAGER, SOCKET: str(launch_path)}) as (authority, _):
        first = issue(authority, launch_path, first_key)
        assert redeem(authority, first)[0] == 204
        second = issue(authority, launch_path, second_key)
        status, headers, _ = redeem(authority, second)
        assert status == 204
        cookie = headers['Set-Cookie'].split(';', 1)[0]
        assert session_request(authority, 'connect', cookie)[0] == 401
        assert session_request(authority, 'connect', cookie, rpc={'ticket': first})[0] == 401
        assert headers['X-Skillstore-Launch'] == 'tab-v1'
        assert headers['Access-Control-Expose-Headers'] == 'X-Skillstore-Launch'
        status, _, body = session_request(authority, 'connect', cookie, rpc={'ticket': second})
        assert status == 200
        assert browser_rpc(authority, cookie, json.loads(body)['session'], 'info')[0] == 200
        assert session_request(authority, 'connect', cookie, rpc={'ticket': second})[0] == 401


def test_agent_manager_grants_must_be_refreshed_when_reviewer_membership_changes(registry, launch_path):
    agent = 'agent-fixture'
    key = add_token(registry.root, agent, 'agent')
    assert registry.config()['policy']['allow_agent_review'] is False
    with serve(registry, {ORIGIN: MANAGER, SOCKET: str(launch_path)}) as (authority, _):
        cookie, ticket = session_cookie(authority, launch_path, key)
        live = connect(authority, cookie, ticket)
        outstanding = issue(authority, launch_path, key)
        assert browser_rpc(authority, cookie, live, 'info')[0] == 200
        registry.set_reviewers(make_actor('owner'), add=[agent])
        assert redeem(authority, outstanding)[0] == 401
        assert browser_rpc(authority, cookie, live, 'info')[0] == 401
        fresh, fresh_ticket = session_cookie(authority, launch_path, key)
        assert browser_rpc(authority, fresh, connect(authority, fresh, fresh_ticket),
                           'tracked_access')[1]['result']['review'] is False


@contextmanager
def serve_in_process(registry, launch_path):
    with make_server(str(registry.root), require_token_for_read=True, quiet=True) as httpd:
        config = str(launch_path), MANAGER
        httpd.manager_launch, issuer = manager_launch.start(httpd, httpd.RequestHandlerClass.store, config)
        worker = threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': 0.1})
        worker.start()
        try:
            yield f'127.0.0.1:{httpd.server_port}'
        finally:
            httpd.shutdown()
            worker.join()
            httpd.manager_launch.shutdown()
            issuer.join()
            httpd.manager_launch.server_close()


def test_tickets_are_capped_expiring_and_atomic(registry, launch_path, monkeypatch):
    now = 120.0
    monkeypatch.setattr(manager_launch, 'time', SimpleNamespace(monotonic=lambda: now))
    key = add_token(registry.root, 'reader')
    with serve_in_process(registry, launch_path) as authority:
        tickets = [issue(authority, launch_path, key) for _ in range(32)]
        assert len(set(tickets)) == 32
        assert request(authority, ISSUE, path=launch_path, headers={'Authorization': 'Bearer ' + key})[0] == 429
        now += 20.0
        assert redeem(authority, tickets[0])[0] == 401
        ticket = issue(authority, launch_path, key)
        with ThreadPoolExecutor(2) as pool:
            attempts = list(pool.map(lambda _: redeem(authority, ticket), range(2)))
        assert sorted(result[0] for result in attempts) == [204, 401]
        cookie = next(headers['Set-Cookie'].split(';', 1)[0] for status, headers, _ in attempts if status == 204)
        lease = connect(authority, cookie, ticket)
        assert browser_rpc(authority, cookie, lease, 'info')[0] == 200
        now += 8 * 60 * 60
        assert browser_rpc(authority, cookie, lease, 'info')[0] == 401
        cookie, ticket = session_cookie(authority, launch_path, key)
        now += manager_launch.TICKET_TTL
        assert session_request(authority, 'connect', cookie, rpc={'ticket': ticket})[0] == 401


def test_tracked_session_rechecks_key_after_waiting_for_sqlite(registry, launch_path, monkeypatch):
    entered = threading.Event()
    original_db = AgentLibrary._db

    @contextmanager
    def witness(library, write=False):
        if write:
            entered.set()  # An authenticated request reached the real tracked writer.
        with original_db(library, write=write) as db:
            yield db

    key = add_token(registry.root, 'agent-one', 'agent')
    contents = {'SKILL.md': (b'---\nname: fixture\ndescription: Fixture skill.\n---\n', False)}
    packed = base64.b64encode(package.pack(contents)).decode('ascii')
    library = AgentLibrary(registry, {**make_actor('agent-one', 'agent'), 'authenticated': True})
    initial = library.tracked_save(packed, 0)
    changed = base64.b64encode(package.pack({**contents, 'notes.md': (b'new bytes', False)})).decode('ascii')
    db = sqlite3.connect(library.path)
    # Hold the actual private writer until prior-key revocation has committed.
    db.execute('BEGIN IMMEDIATE')
    monkeypatch.setattr(AgentLibrary, '_db', witness)
    try:
        with serve_in_process(registry, launch_path) as authority:
            cookie, ticket = session_cookie(authority, launch_path, key)
            lease = connect(authority, cookie, ticket)
            assert browser_rpc(authority, cookie, lease, 'tracked_list', owner='agent-other')[0] == 403
            assert browser_rpc(authority, cookie, lease, 'tracked_history', name='fixture')[1]['result'][0] == initial
            with ThreadPoolExecutor(1) as worker:
                rpc = worker.submit(browser_rpc, authority, cookie, lease, 'tracked_save',
                                    package_b64=changed, expected_revision=1)
                assert entered.wait(2)
                assert not rpc.done()
                try:
                    assert revoke_tokens(registry.root, 'agent-one') == 1
                finally:
                    db.rollback()
                assert rpc.result(timeout=3)[0] == 401
    finally:
        db.close()
    assert library.tracked_history('fixture') == [initial]


def test_owner_and_manager_sessions_keep_explicit_tab_identity(registry, launch_path):
    api = pytest.importorskip("playwright.sync_api")
    from skillstore.owner_enrollment import issue as issue_owner

    key = add_token(registry.root, "reviewer", tracked_operator=True)
    person_key = add_token(registry.root, "person")
    private = registry.root.parent / "owner-browser"
    private.mkdir(mode=0o700)
    code = issue_owner(registry, str(private), "person")
    password = "Synthetic owner account password"
    with (
        manager_page() as manager,
        serve(
            registry,
            {ORIGIN: manager, SOCKET: str(launch_path)},
            extra_args=["--browser-owner-dir", str(private)],
        ) as (authority, _),
        api.sync_playwright() as pw,
    ):
        url = "http://" + authority
        browser = pw.chromium.launch(
            executable_path=os.getenv("SKILLSTORE_TEST_CHROMIUM"), chromium_sandbox=True
        )
        try:
            context = browser.new_context()
            page = context.new_page()

            def manager_launch(tab):
                tab.goto(manager)
                ticket = issue(authority, launch_path, key)
                assert (
                    tab.evaluate(
                        """async ([target, ticket]) => (await fetch(target, {
                    method:'POST', credentials:'include', body:new URLSearchParams({ticket}),
                    cache:'no-store',redirect:'error',referrerPolicy:'no-referrer'})).status""",
                        [url + REDEEM, ticket],
                    )
                    == 204
                )
                tab.goto(url + "/#manager-launch=" + ticket)

            manager_launch(page)
            assert not page.evaluate("location.hash")
            api.expect(
                page.get_by_role("button", name="Administration")
            ).to_be_visible()
            page.get_by_role("button", name="Disconnect", exact=True).click()
            enrollment = page.locator("#owner-enrollment")
            api.expect(enrollment).to_be_visible()
            enrollment.get_by_label("One-time enrollment code").fill(code)
            enrollment.get_by_label("Username").fill("person")
            enrollment.get_by_label("Password").fill(password)
            enrollment.get_by_role("button", name="Create account").click()
            login = page.locator("#owner-login")
            api.expect(login).to_be_visible()
            login.get_by_label("Username").fill("person")
            login.get_by_label("Password").fill(password)
            login.get_by_role("button", name="Sign in").click()
            api.expect(page.get_by_role("button", name="Sign out")).to_be_visible()
            api.expect(page.get_by_role("button", name="Administration")).to_be_hidden()

            # A different Manager actor becomes available in the same browser.
            other = context.new_page()
            manager_launch(other)
            api.expect(other.get_by_role("button", name="Administration")).to_be_visible()
            other.reload()
            api.expect(other.get_by_text("Reopen Skillstore from Manager to connect again.")).to_be_visible()
            api.expect(other.get_by_role("button", name="Global catalog")).to_be_hidden()
            other.close()
            page.reload()
            api.expect(page.get_by_role("button", name="Sign out")).to_be_visible()
            api.expect(page.get_by_role("button", name="Administration")).to_be_hidden()

            fresh = context.new_page()
            fresh.goto(url)
            api.expect(
                fresh.get_by_text(
                    "Continue as the owner, or reopen Skillstore from Manager.",
                    exact=True,
                )
            ).to_be_visible()
            api.expect(
                fresh.get_by_role("button", name="Global catalog")
            ).to_be_hidden()
            manager_launch(fresh)
            api.expect(
                fresh.get_by_role("button", name="Administration")
            ).to_be_visible()
            fresh.close()

            # Explicit owner logout must not silently restore the other actor.
            with page.expect_response(url + '/login/owner/session/logout') as logout:
                page.get_by_role("button", name="Sign out").click()
            assert logout.value.status == 204
            api.expect(login).to_be_visible()
            reconnects = []
            page.on('request', lambda req: reconnects.append(req.url)
                    if req.url.endswith('/session/connect') else None)
            page.reload()
            api.expect(login).to_be_visible()
            api.expect(page.get_by_role("button", name="Global catalog")).to_be_hidden()
            assert not reconnects
            # The merged access-token refresh stays independent of both paths.
            page.get_by_text("Use an access token instead", exact=True).click()
            page.get_by_label("Skillstore access token").fill(person_key)
            page.get_by_role("button", name="Connect", exact=True).click()
            api.expect(page.get_by_role("button", name="Global catalog")).to_be_visible()
            page.reload()
            api.expect(page.get_by_role("button", name="Global catalog")).to_be_visible()
            api.expect(page.get_by_role("button", name="Administration")).to_be_hidden()
            api.expect(page.get_by_role("button", name="Sign out")).to_be_hidden()
            manager_launch(page)
            api.expect(page.get_by_role("button", name="Administration")).to_be_visible()
            page.reload()
            api.expect(page.get_by_text("Reopen Skillstore from Manager to connect again.")).to_be_visible()
            api.expect(page.get_by_role("button", name="Global catalog")).to_be_hidden()
        finally:
            browser.close()
