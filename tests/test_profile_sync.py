"""Exercise both clients' backup, catalog and private distribution against both servers."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from skillstore import package
from skillstore.install import Installation
from skillstore.remote import RemoteStore
from skillstore.server import add_token, make_server
from skillstore.store import LocalStore, make_actor

BINARY = os.environ.get('SKILLSTORE_SYNC_BINARY') or os.environ.get('SKILLSTORE_TEST_NATIVE')


@pytest.fixture(params=['python'] + (['rust'] if BINARY else []))
def client_binary(request, tmp_path):
    if request.param == 'rust':
        return BINARY
    script = tmp_path / 'soulsteads-skillstore'
    script.write_text(f'#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(Path(__file__).resolve().parents[1] / "src")!r})\n'
                      'from skillstore.cli import main\nraise SystemExit(main())\n')
    script.chmod(0o700)
    return str(script)


@pytest.mark.parametrize('runtime,relative,names', [
    ('hermes', 'plugins/skillstore-sync', ['__init__.py', 'plugin.yaml', 'sync.py']),
    ('openclaw', 'integrations/openclaw/skillstore-sync', ['index.js', 'openclaw.plugin.json', 'package.json']),
])
def test_export_matching_host_plugin(client_binary, tmp_path, runtime, relative, names):
    source = Path(__file__).resolve().parents[1] / relative
    parent = tmp_path / 'plugins'
    parent.mkdir(mode=0o700)
    output = parent / 'skillstore-sync'

    def export(path, ok=False):
        result = subprocess.run([client_binary, 'sync-plugin', runtime, path], timeout=10,
                                capture_output=True, text=True)
        if ok:
            assert not result.returncode, result.stderr
            assert json.loads(result.stdout) == dict(runtime=runtime, directory=str(output), files=names)
        else:
            assert result.returncode and not result.stdout

    export('relative')
    indirect = tmp_path / 'redirect'
    indirect.symlink_to(parent, target_is_directory=True)
    export(indirect / 'skillstore-sync')
    output.symlink_to(tmp_path / 'missing')
    export(output)
    assert output.is_symlink() and not output.exists()
    output.unlink()
    parent.chmod(0o777)
    export(output)
    parent.chmod(0o700)
    export(output, True)
    assert sorted(file.name for file in output.iterdir()) == names
    for file in output.iterdir():
        assert file.read_bytes() == (source / file.name).read_bytes()
        assert file.stat().st_mode & 0o777 == 0o600
    (output / names[0]).write_text('keep my copy')
    export(output)
    assert (output / names[0]).read_text() == 'keep my copy'
    assert sorted(parent.iterdir()) == [output]


def skill(target, name, body, category=''):
    path = target / category / name
    path.mkdir(parents=True, exist_ok=True)
    (path / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: Useful fixture.\n---\n\n{body}\n')
    return path


def sync(request, error=None, *, reported=True):
    result = subprocess.run([request['executable'], 'auto-sync'], input=json.dumps(request), capture_output=True,
                            timeout=20, text=True)
    assert 'sks_' not in result.stdout + result.stderr
    if error:
        assert result.returncode and result.stderr.strip() == error
        return
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    if 'resume' in request:
        assert set(output) == {'resume'}
        return output['resume']
    assert output['reported'] is reported
    return output


@pytest.fixture
def site(tmp_path, browser_server, client_binary):
    store = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    with browser_server(store.root) as url:
        admin = RemoteStore(url, add_token(store.root, 'admin', tracked_operator=True))
        reviewer = RemoteStore(url, add_token(store.root, 'reviewer'))
        requests, clients = {}, {}
        for owner, scope in [('author', 'hermes-profile'), ('worker', 'harness-profile'),
                             ('reader', 'openclaw-workspace'), ('extra', 'openclaw-profile')]:
            profile = tmp_path / owner
            profile.mkdir(mode=0o700)
            root = tmp_path / 'workspace' if scope.endswith('workspace') else profile
            root.mkdir(exist_ok=True, mode=0o700)
            token_file = tmp_path / (owner + '.token')
            token = add_token(store.root, owner, 'agent')
            clients[owner] = RemoteStore(url, token)
            token_file.write_text(token + '\n')
            token_file.chmod(0o600)
            requests[owner] = dict(schema=1, profile=str(profile), root=str(root), scope=scope,
                state_dir=str(profile / 'skillstore-sync'), owner=owner, registry=url.rstrip('/'),
                token_file=str(token_file), executable=client_binary,
                profile_sync=dict(backup=True, catalog_updates=True, groups=[]))
        yield store, admin._call, reviewer._call, requests, clients


def test_late_report_does_not_repeat_a_saved_revision(tmp_path, client_binary):
    """Hold one committed report past the local timeout, then check the next pass."""
    from contextlib import suppress
    from threading import Event, Thread

    registry = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    token = tmp_path / 'author.token'
    token.write_text(add_token(registry.root, 'author', 'agent'))
    token.chmod(0o600)
    home = tmp_path / 'author'
    home.mkdir(mode=0o700)
    skill(home / 'skills', 'guide', 'Keep this revision.')
    with make_server(str(registry.root), require_token_for_read=True, quiet=True) as server:
        release = Event()
        send = server.RequestHandlerClass._send

        def delayed(handler, status, payload):
            if status == 200 and 'reported_at' in (payload.get('result') or {}):
                release.wait(3)
            with suppress(BrokenPipeError, ConnectionResetError):
                send(handler, status, payload)

        server.RequestHandlerClass._send = delayed
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}'
            request = dict(schema=1, profile=str(home), root=str(home), state_dir=str(home / 'skillstore-sync'),
                           scope='hermes-profile', owner='author', registry=url, executable=client_binary,
                           token_file=str(token), profile_sync=dict(backup=True, request_timeout_secs=1))
            first = sync(request, reported=False)
            assert first['skills']['guide'] == dict(status='saved', revision=1)
            release.set()
            request['profile_sync']['request_timeout_secs'] = 60
            assert sync(request)['skills']['guide'] == dict(status='unchanged', revision=1)
            client = RemoteStore(url, token.read_text())
            assert len(client._call('tracked_history', name='guide')) == 1
            assert 'request_timeout_secs' not in client._call('tracked_sync_status')['summary']
        finally:
            release.set()
            server.shutdown()
            thread.join(5)


def test_profile_preview_works_offline_without_a_token_or_journal(tmp_path, client_binary):
    profile = tmp_path / 'offline'
    profile.mkdir(mode=0o700)
    root = profile / 'skills'
    source = skill(root, 'guide', 'keep these bytes private', 'team')
    (source / 'note.txt').write_bytes(b'body')
    skill(root, 'personal', 'excluded')
    skill(root, 'shipped', 'vendor')
    (root / '.bundled_manifest').write_text('shipped:abcd\\n')
    skill(root, 'from-hub', 'vendor').joinpath('.clawhub').mkdir()
    skill(root, 'credential', 'sks_' + 'x' * 32)
    skill(root, 'invalid', 'body').joinpath('SKILL.md').write_text('broken skill')
    skill(root, 'duplicate', 'a', 'one')
    skill(root, 'duplicate', 'b', 'two')
    request = dict(schema=1, profile=str(profile), root=str(profile), scope='hermes-profile',
                   registry='http://127.0.0.1:1', owner='offline', executable=client_binary,
                   token_file=str(tmp_path / 'missing.token'), state_dir=str(profile / 'skillstore-sync'),
                   profile_sync=dict(backup=True, catalog_updates=True, groups=['team'], exclude=['personal']))

    def snapshot():
        return {str(path): path.stat().st_mtime_ns for path in profile.rglob('*')}

    before = snapshot()
    for flags, body in [(['--preview'], request), ([], request | dict(preview=True)),
                        (['--preview'], request | dict(preview=True))]:
        result = subprocess.run([client_binary, 'auto-sync', *flags], text=True, capture_output=True,
                                input=json.dumps(body), timeout=10)
        assert result.returncode == 0, result.stderr
        assert 'private' not in result.stdout and 'sks_' not in result.stdout and not result.stderr
        assert json.loads(result.stdout) == dict(
            status='preview', summary=dict(eligible=1, blocked=3, skipped=3),
            skills=dict(guide=dict(status='eligible', files=2, bytes=(source / 'SKILL.md').stat().st_size + 4),
                        credential=dict(status='sensitive-content'), invalid=dict(status='invalid-skill'),
                        duplicate=dict(status='ambiguous-source')))
    for invalid in (False, None, 'false', 0):
        sync(request | dict(preview=invalid), 'invalid-config')
    sync(request | dict(preview=True, profile_sync=dict(catalog_updates=True)), 'invalid-config')
    sync(request | dict(preview=True, resume=dict(name='guide', revision=3, previous_revision=2, source_revision=1,
                                                 digest='sha256:' + '0'*64)), 'invalid-config')
    assert before == snapshot()
    assert not (profile / 'skillstore-sync').exists()


def test_private_profile_handles_group_umask_but_refuses_shared_files(site):
    _, admin, _, requests, clients = site
    config = requests['author']
    profile = Path(config['root'])
    root = profile / 'skills'
    doc = skill(root, 'guide', 'normal', 'writing')
    for directory in (root, root / 'writing', doc):
        directory.chmod(0o775)
    (doc / 'SKILL.md').chmod(0o664)
    assert sync(config)['summary']['saved'] == 1
    extra = doc / 'extra'
    extra.mkdir()
    secret = extra / 'file'
    secret.write_text('changed')
    secret.chmod(0o666)
    assert sync(config)['summary']['issues'] == {'unsafe-file': 1}
    secret.chmod(0o644)
    extra.chmod(0o777)
    assert sync(config)['summary']['issues'] == {'unsafe-file': 1}
    extra.chmod(0o755)
    profile.chmod(0o755)
    sync(config, 'unsafe-file')
    root.chmod(0o700)
    assert sync(config)['summary']['saved'] == 1
    assert len(clients['author']._call('tracked_history', name='guide')) == 2
    assert admin('tracked_sync_status', owner='author')['summary']['blocked'] == 0


def test_inventory_counts_blocked_names_toward_the_profile_limit(site):
    _, admin, _, requests, _ = site
    config = requests['author']
    root = Path(config['root']) / 'skills'
    root.mkdir(mode=0o700)
    for index in range(1025):
        (root / f'link-{index}').symlink_to('missing')
    sync(config, 'inventory-limit')
    assert not admin('tracked_list', owner='author')


def test_profile_inventory_and_drift(site, tmp_path):
    _, admin, _, requests, clients = site
    config = requests['author']
    root = Path(config['root']) / 'skills'
    doc = skill(root, 'docs', 'first', 'writing')
    skill(root, 'summaries', 'first')
    skill(root, 'duplicate', 'first', 'a')
    skill(root, 'duplicate', 'second', 'b')
    skill(root, 'bundled', 'vendor', 'core')
    (root / '.bundled_manifest').write_text('bundled:123456\n')
    skill(root, 'hub', 'vendor')
    (root / '.hub').mkdir()
    (root / '.hub' / 'lock.json').write_text('{"installed":{"hub":{}}}')
    skill(root, 'extern', 'managed').joinpath('.clawhub').mkdir()
    skill(root, 'private', clients['author'].token)
    skill(root, 'leaky', clients['worker'].token)
    (root / 'link').symlink_to(doc, target_is_directory=True)
    skill(root, 'bad', 'bad').joinpath('nested-link').symlink_to(doc / 'SKILL.md')
    status = sync(config)
    assert status['summary']['saved'] == 2
    assert status['skills']['private']['status'] == 'sensitive-content'
    assert status['skills']['duplicate']['status'] == 'ambiguous-source'
    assert status['skills']['bad']['status'] == 'invalid-skill'
    report = admin('tracked_sync_status', owner='author')['summary']
    assert report == status['summary']
    assert report['issues'] == {'sensitive-content': 2, 'ambiguous-source': 2, 'invalid-skill': 1}
    assert report['blocked'] == 5 and report['skipped'] == status['skipped'] == 3
    assert 'leaky' not in json.dumps(report) and 'private' not in json.dumps(report)
    assert [row['name'] for row in clients['author']._call('tracked_list')] == ['docs', 'summaries']
    assert sync(config)['summary']['unchanged'] == 2
    skill(root, 'docs', 'second', 'writing')
    skill(root, 'new', 'added', 'new-category')
    assert sync(config)['summary']['saved'] == 2
    assert sync(config)['skills']['docs'] == dict(status='unchanged', revision=2)
    # Simulate a private change from the web console.
    other = skill(tmp_path / 'external', 'docs', 'remote')
    import base64
    admin('tracked_save', owner='author', expected_revision=2,
          package_b64=base64.b64encode(package.pack(package.read_tree(other))).decode())
    assert sync(config)['skills']['docs']['status'] == 'remote-drift'
    assert b'second' in (doc / 'SKILL.md').read_bytes()
    assert len(clients['author']._call('tracked_history', name='docs')) == 3
    assert 'sks_' not in (Path(config['state_dir']) / 'state.json').read_text()
    assert admin('tracked_agents')[0]['summary']['runtime'] == 'hermes-profile'
    sync(config | dict(owner='worker'), 'state-mismatch')
    sync(config | dict(token_file=requests['worker']['token_file']), 'permission-denied')
    sync(config | dict(profile_sync={}), 'invalid-config')
    for invalid in (0, 61, True, '3', None, 1.5):
        sync(config | dict(profile_sync=dict(backup=True, request_timeout_secs=invalid)), 'invalid-config')
    sync(config | dict(profile_sync={'backup': True, 'publish': True}), 'invalid-config')
    sync(config | dict(skills={'docs': {'expected_revision': 0}}), 'invalid-config')


def test_local_skill_lists_apply_to_both_directions_without_reporting_names(site, tmp_path):
    store, admin, _, requests, clients = site
    config = requests['author']
    target = Path(config['root']) / 'skills'
    skill(target, 'new-docs', 'back up')
    skill(target, 'sensitive-project', 'skip this')
    policy = dict(backup=True, catalog_updates=True)
    for invalid in ({'include': ['new-docs']}, policy | {'exclude': []},
                    policy | {'include': ['new-docs'], 'exclude': ['other']},
                    policy | {'include': ['a', 'a']}, policy | {'exclude': ['BAD']},
                    policy | {'include': [f'item-{i}' for i in range(129)]}):
        sync(config | dict(profile_sync=invalid), 'invalid-config')
    for version in ('1.0.0', '2.0.0'):
        tree = package.read_tree(skill(tmp_path / 'published', 'public', version))
        store.submit(package.pack(tree), version, actor=make_actor('publisher'))
        store.review('public', version, 'approve', actor=make_actor('reviewer'))
        if version == '1.0.0':
            Installation(target).install(clients['author'], 'public')
    scoped = config | dict(profile_sync=policy | {'include': ['new-docs']})
    result = sync(scoped)
    assert result['skills'] == {'new-docs': {'status': 'saved', 'revision': 1}}
    assert '1.0.0' in (target / 'public/SKILL.md').read_text()
    assert result['summary']['selection'] == 'include' and result['summary']['skipped'] == 2
    assert result['summary'] == admin('tracked_sync_status', owner='author')['summary']
    assert 'new-docs' not in json.dumps(result['summary'])
    assert 'sensitive-project' not in json.dumps(result)
    scoped = config | dict(profile_sync=policy | {'exclude': ['sensitive-project']})
    result = sync(scoped)
    assert result['summary']['selection'] == 'exclude'
    assert result['summary']['unchanged'] == result['summary']['updated'] == 1
    assert '2.0.0' in (target / 'public/SKILL.md').read_text()
    assert [row['name'] for row in clients['author']._call('tracked_list')] == ['new-docs']
    assert sync(config)['skills']['sensitive-project']['revision'] == 1


def test_restore_profile_revision_is_explicit_local_and_repeatable(site):
    _, admin, reviewer, requests, clients = site
    config = requests['author']
    root = Path(config['root']) / 'skills'
    state = Path(config['state_dir']) / 'state.json'
    skill(root, 'docs', 'first', 'team')
    skill(root, 'sibling', 'original')
    sync(config)
    first = admin('tracked_package', name='docs', owner='author', revision=1)
    skill(root, 'docs', 'second', 'team')
    assert sync(config)['skills']['docs'] == {'status': 'saved', 'revision': 2}
    unchanged = state.stat()
    assert sync(config)['summary']['unchanged'] == 2
    assert os.path.samestat(unchanged, state.stat()), 'idle sync must not rewrite the local journal'
    head = admin('tracked_save', owner='author', expected_revision=2, package_b64=first['package_b64'])
    assert sync(config)['skills']['docs']['status'] == 'remote-drift'
    skill(root, 'sibling', 'do not back up this edit during resume')
    report = admin('tracked_sync_status', owner='author')
    before = state.read_bytes()
    selected = dict(name='docs', source_revision=1, previous_revision=2, revision=3, digest=head['digest'])
    resume = config | dict(resume=selected)
    sync(resume | dict(profile_sync=dict(catalog_updates=True)), 'invalid-config')
    sync(resume | dict(profile_sync=dict(backup=True, exclude=['docs'])), 'invalid-config')
    sync(resume, 'resume-local-mismatch')
    skill(root, 'docs', 'first', 'team')
    duplicate = skill(root, 'docs', 'first')
    sync(resume, 'resume-local-mismatch')
    (duplicate / 'SKILL.md').unlink()
    duplicate.rmdir()
    sync(config | dict(resume=selected | dict(digest='sha256:'+'0'*64)), 'resume-head-mismatch')
    assert before == state.read_bytes()
    expected = dict(name='docs', revision=3, digest=head['digest'])
    assert sync(resume) == dict(status='resumed', **expected)
    assert sync(resume) == dict(status='already-resumed', **expected)
    assert admin('tracked_sync_status', owner='author') == report
    assert not reviewer('tracked_reviews')
    assert len(clients['author']._call('tracked_history', name='sibling')) == 1
    assert len(clients['author']._call('tracked_history', name='docs')) == 3
    skill(root, 'docs', 'fourth', 'team')
    assert sync(config)['skills']['docs'] == {'status': 'saved', 'revision': 4}


def test_approved_group_round_trip(site):
    _, admin, reviewer, requests, clients = site
    definition = admin('tracked_group_save', id='writing', publisher='author',
                       agents=['worker', 'reader'], skills=['docs'])
    def confirmed():
        detail = admin('tracked_group_status', id='writing', expected_generation=definition['generation'])
        return {r['owner'] for r in detail['members'] if r.get('confirmed') == ['docs']}

    for request in requests.values():
        request['profile_sync']['groups'] = ['writing']
    source = Path(requests['author']['root']) / 'skills'
    skill(source, 'docs', 'initial')
    skill(source, 'other', 'not shared')
    def filter_docs(owner):
        request = requests[owner]
        return sync(request | dict(profile_sync=request['profile_sync'] | {'exclude': ['docs']}))

    assert filter_docs('author')['summary']['pending'] == 0
    assert reviewer('tracked_reviews') == []
    assert sync(requests['author'])['summary']['pending'] == 1
    assert sync(requests['author'])['summary']['pending'] == 1
    assert sync(requests['extra'])['summary']['issues'] == {'group-missing': 1}
    assert sync(requests['worker'])['skills'] == {}
    worker = Path(requests['worker']['root']) / 'skills'
    reader = Path(requests['reader']['root']) / 'skills'
    assert not worker.exists()
    task, = reviewer('tracked_reviews')
    reviewer('tracked_decide_selected', id=task['id'], decision='approve', agents=task['agents'])
    assert filter_docs('worker')['skills'] == {}
    assert not (worker / 'docs').exists()
    assert not confirmed()
    for name, path in [('worker', worker), ('reader', reader)]:
        assert sync(requests[name])['summary']['updated'] == 1
        assert name in confirmed()
        assert 'initial' in (path / 'docs' / 'SKILL.md').read_text()
        assert not (path / 'other').exists()
        assert sync(requests[name])['skills'] == {'docs': {'status':'unchanged'}}
        assert clients[name]._call('tracked_list') == []
    assert confirmed() == {'reader', 'worker'}
    local = worker / 'docs/SKILL.md'
    original = local.read_text()
    local.write_text(original + 'a local edit')
    assert sync(requests['worker'])['summary']['issues'] == {'local-edits': 1}
    assert confirmed() == {'reader'}
    local.write_text(original)
    assert sync(requests['worker'])['skills']['docs']['status'] == 'unchanged'
    assert confirmed() == {'reader', 'worker'}
    skill(source, 'docs', 'second')
    assert sync(requests['author'])['summary']['pending'] == 1
    task, = reviewer('tracked_reviews')
    reviewer('tracked_decide_selected', id=task['id'], decision='approve', agents=task['agents'])
    assert not confirmed()
    # An explicit uninstall keeps the recipient opted out of future writes.
    Installation(reader).uninstall('docs')
    assert sync(requests['reader'])['skills']['docs']['status'] == 'uninstalled'
    assert sync(requests['worker'])['summary']['updated'] == 1
    assert 'second' in (worker / 'docs' / 'SKILL.md').read_text()
    assert confirmed() == {'worker'}
    skill(source, 'docs', 'rejected')
    sync(requests['author'])
    task, = reviewer('tracked_reviews')
    reviewer('tracked_decide_selected', id=task['id'], decision='reject', agents=task['agents'])
    assert sync(requests['author'])['groups']['rejected'] == 1
    assert admin('tracked_sync_status', owner='author')['summary']['issues'] == {'group-rejected': 1}
    assert sync(requests['worker'])['summary']['unchanged'] == 1
    assert confirmed() == {'worker'}
    admin('tracked_group_delete', id='writing', expected_generation=definition['generation'])
    assert sync(requests['worker'])['groups']['matched'] == []
    assert 'second' in (worker / 'docs' / 'SKILL.md').read_text()
    assert clients['reader'].list_skills() == []


def test_approved_publisher_handoff_preserves_local_history_and_rollback(site):
    _, admin, reviewer, requests, clients = site
    base = dict(id='handoff', agents=['worker'], skills=['docs'])
    group = admin('tracked_group_save', **base, publisher='author')
    for request in requests.values():
        request['profile_sync']['groups'] = ['handoff']
    target = Path(requests['worker']['root']) / 'skills'
    install = Installation(target)
    local = target / 'docs/SKILL.md'

    def release(owner, content):
        skill(Path(requests[owner]['root']) / 'skills', 'docs', content)
        assert sync(requests[owner])['summary']['pending'] == 1
        ticket, = reviewer('tracked_reviews')
        return ticket

    def approve(ticket):
        reviewer('tracked_decide_selected', id=ticket['id'], decision='approve', agents=ticket['agents'])

    for content in ('author first', 'author second'):
        ticket = release('author', content)
        approve(ticket)
        assert sync(requests['worker'])['skills']['docs']['status'] == 'updated'
    original = local.read_bytes()
    prior_approved = ticket
    old_pending = release('author', 'author pending')
    group2 = admin('tracked_group_save', **base, publisher='extra', expected_generation=group['generation'])
    assert group2['generation'] != group['generation']
    assert reviewer('tracked_reviews') == []
    from skillstore.errors import Conflict
    with pytest.raises(Conflict):
        approve(old_pending)
    # An existing individual grant remains readable, but its old group
    # generation is no longer an eligible automatic offer.
    assert clients['worker']._call('tracked_assigned_package', id=prior_approved['id'])['assigned']['id'] == prior_approved['id']
    assert clients['worker']._call('tracked_sync_exchange', owner='worker', groups=['handoff'], heads={})['offers'] == []
    replacement = release('extra', 'replacement first')
    assert replacement['revision'] == 1
    assert sync(requests['worker'])['skills'] == {}
    assert local.read_bytes() == original
    approve(replacement)
    local.write_bytes(original + b'\nlocal work\n')
    assert sync(requests['worker'])['skills']['docs']['status'] == 'local-edits'
    local.write_bytes(original)
    active = install.session_begin('handoff')
    assert sync(requests['worker'])['skills']['docs']['status'] == 'session-active'
    install.session_end(active['session'])
    assert sync(requests['worker'])['skills']['docs']['status'] == 'updated'
    assert b'replacement first' in local.read_bytes()
    current, = install.status()['installed']
    assert current['provenance']['publisher'] == 'extra'
    assert current['provenance']['generation'] == group2['generation']
    assert current['history'][-1]['receipt']['provenance']['publisher'] == 'author'
    assert current['history'][-1]['receipt']['provenance']['generation'] == group['generation']
    status = admin('tracked_group_status', id='handoff', expected_generation=group2['generation'])
    assert next(member for member in status['members'] if member['owner'] == 'worker')['confirmed'] == ['docs']
    first_version = current['version']
    # An ambiguous local receipt cannot silently claim a publisher, even for
    # the exact same ticket. The fixture uses only a disposable local state.
    journal = install.meta / 'state.json'
    saved = journal.read_bytes()
    ambiguous = json.loads(saved)
    del ambiguous['installed']['docs']['provenance']['publisher']
    journal.write_text(json.dumps(ambiguous))
    assert sync(requests['worker'])['skills']['docs']['status'] == 'assignment-source-unknown'
    assert b'replacement first' in local.read_bytes()
    journal.write_bytes(saved)
    approve(release('extra', 'replacement second'))
    assert sync(requests['worker'])['skills']['docs']['status'] == 'updated'
    install.rollback('docs', first_version)
    assert sync(requests['worker'])['skills']['docs']['status'] == 'rollback-held'
    assert b'replacement first' in local.read_bytes()


def test_updates_only_approved_and_clean_with_recovery(site, tmp_path):
    store, _, _, requests, clients = site
    config = requests['reader']
    root = Path(config['root']) / 'skills'
    install = Installation(root)
    name = 'managed'
    source = tmp_path / 'published'

    def publish(version, approve=True):
        tree = package.read_tree(skill(source, name, version))
        store.submit(package.pack(tree), version, actor=make_actor('publisher'))
        if approve:
            store.review(name, version, 'approve', actor=make_actor('reviewer'))

    publish('1.0.0')
    install.install(clients['reader'], name)
    publish('2.0.0', False)
    assert sync(config)['skills'][name]['status'] == 'unchanged'
    store.review(name, '2.0.0', 'approve', actor=make_actor('reviewer'))
    session = install.session_begin('active')
    assert sync(config)['skills'][name]['status'] == 'session-active'
    install.session_end(session['session'])
    file = root / name / 'SKILL.md'
    original = file.read_text()
    file.write_text(original + 'local work')
    assert sync(config)['skills'][name]['status'] == 'local-edits'
    assert file.read_text().endswith('local work')
    file.write_text(original)
    assert sync(config)['skills'][name] == {'status': 'updated', 'version': '2.0.0'}
    assert sync(config)['summary']['unchanged'] == 1
    assert '2.0.0' in file.read_text()
    assert clients['reader']._call('tracked_list') == []
    install.rollback(name, '1.0.0')
    assert sync(config)['skills'][name]['status'] == 'rollback-held'
    assert file.read_text() == original
    publish('3.0.0')
    assert sync(config | {'profile_sync': {'backup': True}})['skills'] == {}
    assert sync(config)['summary']['updated'] == 1
    assert '3.0.0' in file.read_text()


def test_cli_directory_group_lifecycle_and_assignment(client_binary, browser_server, tmp_path):
    store = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    keys = {name: add_token(store.root, name, 'agent') for name in ['author', 'audience', 'other']}
    keys['operator'] = add_token(store.root, 'operator', tracked_operator=True)
    keys['reviewer'] = add_token(store.root, 'reviewer')
    with browser_server(store.root) as url:
        def cli(actor, *args, denied=False):
            result = subprocess.run([client_binary, '--store', url.rstrip('/'), *map(str, args)],
                                    env={**os.environ, 'SKILLSTORE_TOKEN': keys[actor]},
                                    timeout=15, capture_output=True, text=True)
            assert not any(key in result.stdout + result.stderr for key in keys.values())
            if denied:
                assert result.returncode != 0
                return
            assert not result.returncode, result.stderr
            return json.loads(result.stdout)

        def manage(*args, **kwargs):
            return cli('operator', 'tracked', *args, **kwargs)

        assert [entry['owner'] for entry in manage('agents')] == ['audience', 'author', 'other']
        assert manage('sync-status', '--owner', 'author') == cli('author', 'tracked', 'sync-status')
        cli('audience', 'tracked', 'sync-status', '--owner', 'other', denied=True)
        create = ['group-save', 'drafts', '--publisher', 'author', '--skills', 'review', '--agents']
        group = manage(*create, 'audience')
        generation = ['--expected-generation', group['generation']]
        assert manage('groups') == [group]
        assert manage('group-status', 'drafts', *generation)['skills'][0]['head'] is None
        changed = manage(*create, 'audience,other', *generation)
        manage('group-delete', 'drafts', *generation, denied=True)
        assert manage('group-delete', 'drafts', '--expected-generation', changed['generation']) == {'deleted':'drafts'}
        assert manage('groups') == []
        source = skill(tmp_path / 'source', 'review', 'preview and install')
        cli('author', 'tracked', 'save', source, '--expected-revision', 0)
        ticket = cli('author', 'tracked', 'submit', 'review', 1, '1.0.0', '--agents', 'audience')
        dest = tmp_path / 'destination'
        args = ['review', '--assigned', ticket['id'], '--target', dest]
        cli('audience', 'install', *args, denied=True)
        cli('reviewer', 'tracked', 'decide', ticket['id'], 'approve', '--agents', 'audience')
        cli('other', 'preview', *args, denied=True)
        preview = cli('audience', 'preview', *args)['release']
        assert not dest.exists()
        assert preview['digest'] == ticket['digest'] == preview['review']['digest_reviewed']
        receipt = cli('audience', 'install', *args)
        assert receipt['provenance'] == {'type': 'assignment', 'id': ticket['id']}
        assert (dest / 'review' / 'SKILL.md').read_bytes() == (source / 'SKILL.md').read_bytes()
        cli('audience', 'install', *args, '--version', '1.0.0', denied=True)


def test_hermes_registration_and_settled_changes(site, monkeypatch):
    import importlib.util
    from types import SimpleNamespace

    _, _, reviewer, requests, clients = site
    request = requests['author']
    home = Path(request['profile'])
    skills = home / 'skills'
    skill(skills, 'writer', 'initial', 'guides')
    module = Path(__file__).resolve().parents[1] / 'plugins/skillstore-sync/__init__.py'
    monkeypatch.setitem(sys.modules, 'hermes_constants', SimpleNamespace(get_hermes_home=lambda: home))
    spec = importlib.util.spec_from_file_location('skillstore_sync_plugin', module)
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    settings = {key: request[key] for key in ('owner', 'registry', 'token_file', 'executable', 'profile_sync')}
    settings.update(auto_sync=True, timeout_secs=15, interval_minutes=15)
    hooks, idle = {}, {}
    context = SimpleNamespace(get_config=settings.get, register_hook=hooks.__setitem__,
                              register_idle_task=lambda name, callback, **opts: (hooks.update({name: callback}), idle.update(opts)))
    plugin.register(context)
    assert hooks == {}
    settings.update(interval_minutes=120)
    plugin.register(context)
    assert idle['interval_hours'] == 2
    client = clients['author']._call
    assert client('tracked_history', name='writer')[0]['revision'] == 1
    assert client('tracked_sync_status')['summary']['saved'] == 1
    skill(skills, 'writer', 'edit', 'guides')
    observe = hooks['post_tool_call']
    observe('skill_manage', dict(success=True, staged=True))
    observe('skill_manage', dict(success=False))
    hooks['post_curator_run'](dry_run=True)
    assert len(client('tracked_history', name='writer')) == 1
    observe('skill_manage', dict(success=True))
    assert len(client('tracked_history', name='writer')) == 2
    for number, event in enumerate(['on_session_start', 'post_curator_run', 'reconcile'], start=3):
        skill(skills, 'writer', f'change {number}', 'guides')
        hooks[event](dry_run=False)
        assert len(client('tracked_history', name='writer')) == number
    assert reviewer('tracked_reviews') == []


def test_openclaw_multiple_workspace_hooks(site):
    import shutil

    node = shutil.which('node')
    if not node:
        pytest.skip('OpenClaw plugin requires Node.js')
    _, _, reviewer, requests, clients = site
    profile = requests['reader']['profile']
    agents, bindings = [], []
    for agent, name in [('writer', 'reader'), ('assistant', 'extra')]:
        request = requests[name]
        skill(Path(request['root']) / 'skills', agent, name)
        agents.append(dict(id=agent, workspace=request['root']))
        host = {key: request[key] for key in ('owner', 'registry', 'token_file', 'executable', 'profile_sync')}
        bindings.append(dict(agent=agent, scope='workspace', **host))
    payload = dict(agents=agents, bindings=bindings, profile=profile)
    result = subprocess.run([node, str(Path(__file__).with_name('openclaw_sync.mjs'))],
                            input=json.dumps(payload), text=True, capture_output=True, timeout=40)
    assert 'sks_' not in result.stdout + result.stderr
    assert result.returncode == 0, result.stderr
    for owner, skill_name, count in [('reader', 'writer', 3), ('extra', 'assistant', 1)]:
        client = clients[owner]._call
        row, = client('tracked_list')
        assert row['name'] == skill_name and row['revision'] == count
        assert client('tracked_sync_status')['summary']['runtime'] == 'openclaw-workspace'
        assert json.loads((Path(profile) / 'skillstore-sync' / owner / 'state.json').read_text())['binding']['owner'] == owner
    assert reviewer('tracked_reviews') == []
