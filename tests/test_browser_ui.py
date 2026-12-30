from contextlib import contextmanager
import http.client
import hashlib
import json
import os
import re
import socket
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

from skillstore import server as registry
from skillstore import web
from skillstore.server import Handler
from skillstore.store import LocalStore, make_actor


@contextmanager
def rpc_client(url):
    address = urlsplit(url)
    conn = http.client.HTTPConnection(address.hostname, address.port, timeout=3)

    def post(path, headers, method='tracked_access'):
        body = json.dumps({'method': method}).encode()
        if isinstance(headers, dict):
            conn.request('POST', path, body, headers)
        else:
            conn.putrequest('POST', path)
            conn.putheader('Content-Length', str(len(body)))
            for name, value in headers:
                conn.putheader(name, value)
            conn.endheaders(body)
        response = conn.getresponse()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, json.loads(response.read())

    try:
        yield post
    finally:
        conn.close()


def exchange(post, token):
    status, headers, data = post('/v1/browser/session', {
        'Authorization': f'Bearer {token}', 'X-Skillstore-Session': 'connect',
    })
    assert status == 200
    assert headers['cache-control'] == 'no-store'
    cookie, *attributes = headers['set-cookie'].split('; ')
    assert set(attributes) == {'Secure', 'HttpOnly', 'SameSite=Strict', 'Path=/v1/browser/', 'Max-Age=28800'}
    assert set(data) == {'ok', 'selector'} and data['ok'] is True
    assert re.fullmatch(r'[A-Za-z0-9_-]{32}', data['selector'])
    prefix = f"skillstore_session_{data['selector']}="
    assert cookie.startswith(prefix)
    assert re.fullmatch(r'[A-Za-z0-9_-]{43}', cookie[len(prefix):])
    return {'Cookie': cookie, 'X-Skillstore-Session': data['selector']}


def test_browser_session_exchange_authenticates_rpc_only(tmp_path, browser_server):
    store = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    token = registry.add_token(store.root, 'reviewer')
    with browser_server(store.root) as url, rpc_client(url) as post:
        session = exchange(post, token)
        assert post('/v1/browser/rpc', session)[2]['result']['review'] is True
        assert post('/v1/rpc', session)[0] == 403
        assert post('/v1/rpc', {'Authorization': f'Bearer {token}'})[0] == 200


def test_browser_session_checks_selector_and_fetch_metadata_before_dispatch(tmp_path, browser_server):
    store = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    token = registry.add_token(store.root, 'reviewer')
    with browser_server(store.root) as url, rpc_client(url) as post:
        status, headers, _ = post('/v1/browser/session', {
            'Authorization': 'Bearer invalid-fixture-token', 'X-Skillstore-Session': 'connect',
        })
        assert status == 403 and 'set-cookie' not in headers
        status, headers, _ = post('/v1/browser/session', {
            'Authorization': f'Bearer {token}', 'X-Skillstore-Session': 'connect', 'Sec-Fetch-Site': 'same-site',
        })
        assert status == 403 and 'set-cookie' not in headers
        first, second = exchange(post, token), exchange(post, token)
        assert first != second
        assert post('/v1/browser/rpc', {'Cookie': first['Cookie']})[0] == 403
        assert post('/v1/browser/rpc', dict(second, Cookie=first['Cookie']))[0] == 401
        not_a_session = {'X-Skillstore-Session': first['X-Skillstore-Session'], 'Authorization': f'Bearer {token}'}
        assert post('/v1/browser/rpc', not_a_session)[0] == 401
        assert post('/v1/browser/rpc', dict(first, **{'Sec-Fetch-Site': 'cross-site'}))[0] == 403
        assert post('/v1/browser/rpc', first)[0] == 200


def test_browser_session_logout_only_ends_matching_session(tmp_path, browser_server):
    store = LocalStore.init(tmp_path / 'registry', [])
    token = registry.add_token(store.root, 'reader')
    with browser_server(store.root) as url, rpc_client(url) as post:
        first, second = exchange(post, token), exchange(post, token)
        status, headers, body = post('/v1/browser/logout', first)
        assert (status, body) == (200, {'ok': True})
        assert headers['set-cookie'] == f"skillstore_session_{first['X-Skillstore-Session']}=; Path=/v1/browser/; Secure; HttpOnly; SameSite=Strict; Max-Age=0"
        assert post('/v1/browser/rpc', first)[0] == 401
        assert post('/v1/browser/rpc', second)[0] == 200
        assert post('/v1/rpc', {'Authorization': f'Bearer {token}'})[0] == 200
    with browser_server(store.root) as url, rpc_client(url) as post:
        assert post('/v1/browser/rpc', second)[0] == 401
        assert post('/v1/rpc', {'Authorization': f'Bearer {token}'})[0] == 200


def test_browser_session_rechecks_grant_and_token(tmp_path, browser_server):
    store = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    token = registry.add_token(store.root, 'reviewer')
    with browser_server(store.root) as url, rpc_client(url) as post:
        session = exchange(post, token)
        assert post('/v1/browser/rpc', session, method='tracked_reviews')[0] == 200
        store.set_reviewers(make_actor('owner'), remove=['reviewer'])
        assert post('/v1/browser/rpc', session, method='tracked_reviews')[0] == 403
        assert post('/v1/browser/rpc', session)[2]['result']['review'] is False
        assert registry.revoke_tokens(store.root, 'reviewer') == 1
        status, headers, body = post('/v1/browser/rpc', session)
        assert status == 401 and 'set-cookie' not in headers
        assert body == {'ok': False, 'message': 'Session ended. Connect again.'}
        assert post('/v1/rpc', {'Authorization': f'Bearer {token}'})[0] == 403


@pytest.mark.skipif(not os.getenv('SKILLSTORE_TEST_NATIVE'), reason='native transport rejects duplicate admission headers')
def test_native_browser_rejects_ambiguous_admission_headers(tmp_path, browser_server):
    store = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    token = registry.add_token(store.root, 'reviewer')
    with browser_server(store.root) as url, rpc_client(url) as post:
        connect = [('X-Skillstore-Session', 'connect'), ('Authorization', f'Bearer {token}')]
        status, headers, _ = post('/v1/browser/session', [*connect, ('Authorization', 'Bearer invalid-fixture-token')])
        assert status == 403 and 'set-cookie' not in headers
        session = exchange(post, token)
        for extras, expected_status in (
            ([('X-Skillstore-Session', session['X-Skillstore-Session'])], 403),
            ([('Sec-Fetch-Site', 'same-origin'), ('Sec-Fetch-Site', 'cross-site')], 403),
            ([('Cookie', session['Cookie'])], 401),
        ):
            assert post('/v1/browser/rpc', [*session.items(), *extras])[0] == expected_status
        assert post('/v1/browser/rpc', session)[0] == 200


@pytest.mark.skipif(not os.getenv('SKILLSTORE_TEST_NATIVE'), reason='native transport sends 100 Continue before reading the RPC body')
def test_native_browser_rpc_rechecks_revocation_after_body_read(tmp_path, browser_server):
    store = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    token = registry.add_token(store.root, 'reviewer')
    with browser_server(store.root) as url, rpc_client(url) as post:
        session = exchange(post, token)
        assert post('/v1/browser/rpc', session)[2]['result']['review'] is True
        address = urlsplit(url)
        body = b'{"method":"tracked_access"}'
        headers = dict(session, Host=address.netloc, Expect='100-continue', **{'Content-Length': str(len(body))})
        with socket.create_connection((address.hostname, address.port), timeout=3) as connection:
            with connection.makefile('rb') as reader:
                wire = '\r\n'.join(['POST /v1/browser/rpc HTTP/1.1', *[f'{k}: {v}' for k, v in headers.items()], '', ''])
                connection.sendall(wire.encode('ascii'))
                assert reader.readline() == b'HTTP/1.1 100 Continue\r\n'
                assert reader.readline() == b'\r\n'
                assert registry.revoke_tokens(store.root, 'reviewer') == 1
                connection.sendall(body)
                assert reader.readline().split()[1] == b'401'


def test_browser_routes_and_authentication():
    class TestHandler(Handler):
        require_token_for_read = True

    with ThreadingHTTPServer(('127.0.0.1', 0), TestHandler) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
        try:
            for path, content_type in [
                ('/', 'text/html'),
                ('/ui/app.js', 'text/javascript'),
                ('/ui/library.js', 'text/javascript'),
                ('/ui/agents.js', 'text/javascript'),
                ('/ui/sync-issues.json', 'application/json'),
                ('/ui/app.css', 'text/css'),
                ('/ui/favicon.svg', 'image/svg+xml'),
            ]:
                conn.request('GET', path)
                response = conn.getresponse()
                assert response.status == 200
                assert response.getheader('Content-Type', '').startswith(content_type)
                assert response.getheader('X-Soulsteads-Product') == ('skillstore' if path == '/' else None)
                assert response.getheader('Cache-Control') == 'no-store'
                assert "frame-ancestors 'none'" in response.getheader('Content-Security-Policy', '')
                body = response.read()
                assert body
                if path == '/':
                    assert b'class="ss-ui"' in body
                    assert b'data-section="tracked"' in body
                    assert b'data-section="tracked-review"' in body
                    assert b'rel="icon" type="image/svg+xml" href="/ui/favicon.svg"' in body
                    assert body.count(b'class="mark" src="/ui/favicon.svg" width="36" height="36" alt=""') == 2
                    assert "img-src 'self'" in response.getheader('Content-Security-Policy', '')
                elif path == '/ui/app.css':
                    assert body == web.asset_bytes('app.css')
                    assert body.startswith((web.ROOT / 'platform-ui/theme.css').read_bytes() + b'\n')
                    assert response.getheader('Content-Security-Policy') == web.CSP
                elif path == '/ui/favicon.svg':
                    assert body.startswith(b'<svg ')
            for path in ('/ui/unknown', '/ui/platform-ui/theme.css'):
                conn.request('GET', path)
                missing = conn.getresponse()
                assert missing.status == 404
                missing.read()
            conn.close()
            conn.request('POST', '/v1/rpc', '{"method":"list_skills","params":{}}')
            response = conn.getresponse()
            assert response.status in (401, 403)
            assert b'"result"' not in response.read()
        finally:
            conn.close()
            server.shutdown()
            worker.join()


def test_browser_sessions_keep_bearer_rpc_separate_and_recheck_authority(tmp_path, monkeypatch):
    store = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    first = registry.add_token(store.root, 'reviewer')
    second = registry.add_token(store.root, 'reader')
    clock = 1000
    monkeypatch.setattr(registry, 'monotonic', lambda: clock)
    with registry.make_server(store.root, require_token_for_read=True, quiet=True) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)

        def post(path, headers, method='tracked_access'):
            conn.request('POST', path, json.dumps({'method': method}), headers)
            response = conn.getresponse()
            return response.status, response.getheader('Set-Cookie'), json.loads(response.read())

        def connect(token):
            status, cookie, data = post('/v1/browser/session', {
                'Authorization': f'Bearer {token}', 'X-Skillstore-Session': 'connect',
            })
            assert status == 200
            assert {'Secure', 'HttpOnly', 'SameSite=Strict', 'Path=/v1/browser/'} <= set(cookie.split('; '))
            return {'Cookie': cookie.split('; ')[0], 'X-Skillstore-Session': data['selector']}

        rpc = '/v1/browser/rpc'
        try:
            reviewer = connect(first)
            reader = connect(second)
            assert post(rpc, reviewer)[2]['result']['review'] is True
            assert post(rpc, reader)[2]['result']['review'] is False
            assert post(rpc, {'Cookie': reviewer['Cookie']})[0] == 403
            assert post(rpc, {'X-Skillstore-Session': reviewer['X-Skillstore-Session']})[0] == 401
            assert post(rpc, dict(reader, Cookie=reviewer['Cookie']))[0] == 401
            assert post(rpc, dict(reviewer, **{'Sec-Fetch-Site': 'same-site'}))[0] == 403
            assert post('/v1/rpc', reviewer)[0] == 403
            assert post('/v1/rpc', {'Authorization': f'Bearer {first}'})[0] == 200

            assert post('/v1/browser/logout', reader)[0] == 200
            assert post(rpc, reader)[0] == 401
            assert post(rpc, reviewer)[0] == 200
            reader = connect(second)
            read = registry.Handler._read_rpc

            def read_after_revocation(handler):
                request = read(handler)
                registry.revoke_tokens(store.root, 'reader')
                return request

            with monkeypatch.context() as during_read:
                during_read.setattr(registry.Handler, '_read_rpc', read_after_revocation)
                assert post(rpc, reader)[0] == 401
            assert post(rpc, reader)[0] == 401
            assert post(rpc, reviewer)[0] == 200
            clock += registry.BROWSER_TTL
            assert post(rpc, reviewer)[0] == 401
            assert post('/v1/rpc', {'Authorization': f'Bearer {first}'})[0] == 200
        finally:
            conn.close()
            server.shutdown()
            worker.join()


def test_shared_theme_assets_match_independent_public_pin():
    from pathlib import Path

    expected = {
        'platform-ui/theme.css': 'af8b5e40698882a58540adedb722cc47458eba242cff58399ebf232d59845e08',
        'platform-ui/components.json': '43f24a7bc11b045c7190e79f631cfcae7b6d33412ba76313a85409e7abcc630a',
    }
    native = Path(__file__).resolve().parents[1] / 'rust/web_assets'
    if native.is_dir():
        assert native.is_symlink() and native.readlink() == Path('../src/skillstore/web_assets')
    for name, digest in expected.items():
        data = (web.ROOT / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == digest
        if native.is_dir():
            assert (native / name).read_bytes() == data
    pin = json.loads((web.ROOT / 'platform-ui/components.json').read_bytes())
    assert pin['source_commit'] == 'cf856c40882b6c1ef34a207733b09c1fd5e8143b'
    assert pin['components']['ui-theme']['bytes'] == 2187
    assert pin['components']['ui-theme']['file'] == 'theme.css'


def test_webkit_session_cookie_is_bound_to_direct_loopback(tmp_path):
    store = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    token = registry.add_token(store.root, 'reviewer')
    agent = 'Mozilla/5.0 AppleWebKit/605.1.15 Version/60.5 Safari/605.1.15'
    with registry.make_server(store.root, port=0, require_token_for_read=True, quiet=True) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            origin = f'http://127.0.0.1:{server.server_port}'
            native = {'Origin': origin, 'User-Agent': agent, 'Sec-Fetch-Site': 'same-origin'}
            with rpc_client(origin) as post:
                connect = {
                    'Authorization': f'Bearer {token}',
                    'X-Skillstore-Session': 'connect',
                }
                status, headers, body = post('/v1/browser/session', native | connect)
                assert status == 200
                cookie, *attributes = headers['set-cookie'].split('; ')
                assert cookie.startswith(f'soulsteads-skillstore-local-{server.server_port}_')
                assert {'HttpOnly', 'SameSite=Strict', 'Path=/v1/browser/'} <= set(attributes)
                assert 'Secure' not in attributes
                authenticated = native | {'Cookie': cookie, 'X-Skillstore-Session': body['selector']}
                assert post('/v1/browser/rpc', authenticated)[2]['result']['review'] is True
                assert post('/v1/browser/rpc', authenticated | {'X-Forwarded-Proto': 'https'})[0] == 401
                assert post('/v1/browser/rpc', authenticated | {'Origin': 'https://example.invalid'})[0] == 401
                assert post('/v1/browser/rpc', authenticated | {'Host': 'localhost'})[0] == 401
                assert post('/v1/browser/rpc', authenticated | {'User-Agent': 'Chromium/143'})[0] == 401
                assert post('/v1/browser/logout', authenticated)[0] == 200
                assert post('/v1/browser/rpc', authenticated)[0] == 401
        finally:
            server.shutdown()
            worker.join()

def test_api_only_disables_browser_surfaces_without_changing_registry_authority(tmp_path):
    store = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    token = registry.add_token(store.root, 'reviewer')
    with registry.make_server(store.root, require_token_for_read=True, quiet=True, web_ui=False) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
        try:
            for path in web.ASSETS:
                conn.request('GET', path)
                response = conn.getresponse()
                assert response.status == 404, path
                response.read()
            for action in ('session', 'logout', 'rpc'):
                conn.request('POST', '/v1/browser/' + action, '{}', {'Authorization': f'Bearer {token}'})
                response = conn.getresponse()
                assert response.status == 404, action
                assert response.getheader('Set-Cookie') is None
                response.read()
            conn.request('GET', '/v1/health')
            response = conn.getresponse()
            assert response.status == 200
            response.read()
            for headers, expected in [
                ({}, 403),
                ({'Authorization': 'Bearer invalid-fixture-token'}, 403),
                ({'Authorization': f'Bearer {token}'}, 200),
            ]:
                conn.request('POST', '/v1/rpc', json.dumps({'method': 'tracked_access'}), headers)
                response = conn.getresponse()
                assert response.status == expected
                body = json.loads(response.read())
                if expected == 200:
                    assert body['result']['review'] is True
        finally:
            conn.close()
            server.shutdown()
            worker.join()


@pytest.mark.parametrize('env, flag, expected', [
    (None, False, True), ('true', False, True), ('1', False, True),
    ('false', False, False), ('0', False, False), ('true', True, False),
    ('invalid', True, False), ('invalid', False, None),
])
def test_api_only_cli_flag_and_environment(tmp_path, monkeypatch, env, flag, expected):
    from skillstore import cli
    from skillstore.errors import UsageError

    root = LocalStore.init(tmp_path / 'registry', []).root
    if env is None:
        monkeypatch.delenv('SOULSTEADS_WEB_UI', raising=False)
    else:
        monkeypatch.setenv('SOULSTEADS_WEB_UI', env)
    calls = []
    monkeypatch.setattr(registry, 'serve', lambda *args, **kwargs: calls.append((args, kwargs)))
    arguments = cli.parser().parse_args([
        '--store', str(root), 'serve', '--port', '0', '--private-read',
        *(['--no-web-ui'] if flag else []),
    ])
    if expected is None:
        with pytest.raises(UsageError, match='SOULSTEADS_WEB_UI'):
            cli.execute(arguments)
        assert calls == []
    else:
        cli.execute(arguments)
        assert calls == [((str(root), '127.0.0.1', 0, True), {'web_ui': expected})]
