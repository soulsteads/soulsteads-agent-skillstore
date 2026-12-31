"""Profile safety and role changes for managed Skillstore dashboards."""
import json
import secrets
import socket
from types import SimpleNamespace
from uuid import uuid4

import pytest

from skillstore import managed
from skillstore.server import Handler, add_token, make_server, revoke_tokens
from skillstore.store import LocalStore


@pytest.fixture
def profile(tmp_path, monkeypatch):
    path = tmp_path / 'manager-auth.json'
    cfg = dict(manager_origin='https://manager.example.org',
               product_origin='https://registry.example.org', issuer='manager.test',
               team='dev', client_id='registry', client_secret=secrets.token_urlsafe(32),
               principals=[dict(subject=str(uuid4()), account='alex')])
    monkeypatch.setenv('SKILLSTORE_HTTPS_ORIGIN', cfg['product_origin'])
    path.write_text(json.dumps(cfg))
    path.chmod(0o600)
    return path, cfg


def test_restart_blocks_missing_or_readable_secret(profile):
    path, _ = profile
    assert managed.load(path.parent) is not None
    path.chmod(0o644)
    with pytest.raises(ValueError):
        managed.load(path.parent)
    path.unlink()
    with pytest.raises(ValueError):
        managed.load(path.parent)


def test_duplicate_principal_or_local_account_is_rejected(profile):
    path, cfg = profile
    for entry in [dict(subject=str(uuid4()), account='alex'),
                  dict(subject=cfg['principals'][0]['subject'], account='different')]:
        path.write_text(json.dumps(dict(cfg, principals=cfg['principals'] + [entry])))
        with pytest.raises(ValueError):
            managed.load(path.parent)


def test_managed_grants_require_one_live_human(tmp_path):
    handler = SimpleNamespace(store=LocalStore.init(tmp_path / 'registry'))
    root = handler.store.root
    add_token(root, 'alex', kind='agent')
    with pytest.raises(managed.Failure):
        Handler.managed_actor(handler, 'alex')
    add_token(root, 'alex', tracked_operator=True)
    assert Handler.managed_actor(handler, 'alex')['tracked_operator']
    add_token(root, 'alex')
    with pytest.raises(managed.Failure):
        Handler.managed_actor(handler, 'alex')
    revoke_tokens(root, 'alex')
    with pytest.raises(managed.Failure):
        Handler.managed_actor(handler, 'alex')


def test_introspection_requires_pinned_issuer_audience_team_and_expiry(profile, monkeypatch):
    path, cfg = profile
    client = managed.load(path.parent)
    claims = dict(active=True, iss=cfg['issuer'], aud=cfg['client_id'], team=cfg['team'],
                  sub=cfg['principals'][0]['subject'], exp=4102444800)
    monkeypatch.setattr(client, '_post', lambda *args, **kwargs: claims)
    assert str(client._resolve('test')[0]) == claims['sub']
    for field, invalid in dict(active=False, iss='manager.other', aud='another', team='other',
                               sub='invalid', exp=1).items():
        previous, claims[field] = claims[field], invalid
        with pytest.raises(managed.Failure):
            client._resolve('test')
        claims[field] = previous


def test_failed_bind_does_not_commit_managed_mode(profile):
    path, _ = profile
    root = LocalStore.init(path.parent / 'registry').root
    path.rename(root / path.name)
    marker = root / 'manager-auth.required'
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        port = listener.getsockname()[1]
        with pytest.raises(OSError):
            make_server(root, port=port)
        assert not marker.exists()
    with make_server(root, port=port) as server:
        assert server.RequestHandlerClass.manager is not None
        assert marker.exists()


def test_invalid_profile_releases_listener(profile):
    path, _ = profile
    root = LocalStore.init(path.parent / 'registry').root
    path = path.rename(root / path.name)
    path.chmod(0o644)
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    with pytest.raises(ValueError) as failure:
        make_server(root, port=port)
    # Keep the traceback alive to catch reliance on garbage collection.
    path.chmod(0o600)
    with make_server(root, port=port):
        assert failure.value is not None


def test_role_specific_accounts_never_fall_back(profile, monkeypatch):
    path, cfg = profile
    subject = cfg['principals'][0]['subject']
    cfg['principals'] = [dict(subject=subject, role=r, account='alex-' + r)
                         for r in ('viewer', 'operator')]
    path.write_text(json.dumps(cfg))
    client = managed.load(path.parent)
    claims = dict(active=True, iss=cfg['issuer'], aud=cfg['client_id'], team=cfg['team'],
                  sub=subject, exp=4102444800, product_role='viewer')

    def reply(path, **kwargs):
        assert path == 'introspect' and kwargs['role_protocol'] == '1'
        return claims
    monkeypatch.setattr(client, '_post', reply)
    original = client._resolve('test')
    assert client.accounts[original] == 'alex-viewer'
    claims['product_role'] = 'operator'
    assert client._resolve('test') != original
    for role in ('owner', None, []):
        claims['product_role'] = role
        with pytest.raises(managed.Failure):
            client._resolve('test')
