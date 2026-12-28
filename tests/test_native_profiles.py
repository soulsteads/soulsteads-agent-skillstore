"""Real native CLI and browser journeys over a disposable private listener."""
import sqlite3
import json
import os
import subprocess

import pytest

from skillstore import package
from skillstore.agent_library import AgentLibrary
from skillstore.errors import Conflict, NotFound, PermissionDenied, UsageError
from skillstore.install import Installation
from skillstore.remote import RemoteStore
from skillstore.server import add_token
from skillstore.store import LocalStore

NATIVE = os.getenv('SKILLSTORE_TEST_NATIVE')
pytestmark = pytest.mark.skipif(not NATIVE, reason='native profile integration requires SKILLSTORE_TEST_NATIVE')


@pytest.fixture
def registry(tmp_path):
    store = LocalStore.init(tmp_path / 'registry', ['reviewer', 'operator'])
    tokens = {name: add_token(store.root, name, 'agent') for name in ('author', 'alice', 'bob', 'ali')}
    tokens['reviewer'] = add_token(store.root, 'reviewer')
    tokens['operator'] = add_token(store.root, 'operator', tracked_operator=True)
    return store, tokens


def cli(url, token, *args, fails=False):
    result = subprocess.run([NATIVE, '--store', url.rstrip('/'), 'tracked', *map(str, args)],
                            env={**os.environ, 'SKILLSTORE_TOKEN': token}, timeout=10,
                            capture_output=True, text=True)
    if fails:
        assert result.returncode != 0
        return
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def write_skill(path, text):
    path.mkdir(exist_ok=True)
    (path / 'SKILL.md').write_text(f'---\nname: sample-skill\ndescription: A sample skill.\n---\n\n{text}\n')


def test_profile_approval_and_restart(registry, tmp_path, browser_server):
    store, tokens = registry
    root = tmp_path / 'sample-skill'
    write_skill(root, 'First revision')
    with browser_server(store.root) as url:
        def run(user, *args, **kw):
            return cli(url, tokens[user], *args, **kw)
        with pytest.raises(PermissionDenied):
            RemoteStore(url.rstrip('/'), None)._call('tracked_profile')
        assert run('author', 'profile') == {'owner': 'author', 'skills': 0, 'revisions': 0, 'assigned': 0}
        first = run('author', 'save', root, '--expected-revision', 0)
        for user in ('alice', 'reviewer'):
            run(user, 'profile', '--owner', 'author', fails=True)
            run(user, 'history', 'sample-skill', '--owner', 'author', fails=True)
        assert run('operator', 'profile', '--owner', 'author')['skills'] == 1
        run('operator', 'profile', fails=True)
        for invalid in ('', ',', 'bad id', 'alice,alice', '*', ',alice', 'alice,', ','.join(map(str, range(65)))):
            run('author', 'submit', 'sample-skill', 1, '1.0.0', '--agents', invalid, fails=True)
        owner = RemoteStore(url.rstrip('/'), tokens['author'])
        for agents in (None, {}, [], 'alice', [None], ['alice', False]):
            with pytest.raises(UsageError):
                owner._call('tracked_submit_selected', name='sample-skill', revision=1, version='1.0.0', agents=agents)
        assert run('reviewer', 'reviews') == []
        ticket = run('author', 'submit', 'sample-skill', 1, '1.0.0', '--agents', 'bob,alice')
        assert ticket['agents'] == ['alice', 'bob']
        assert run('author', 'submit', 'sample-skill', 1, '1.0.0', '--agents', 'alice,bob') == ticket
        assert run('reviewer', 'reviews') == [ticket]
        assert run('alice', 'assigned') == []
        assert run('operator', 'owners') == ['author']
        ident = ticket['id']
        for user in ('alice', 'author', 'reviewer'):
            run(user, 'assigned-get', ident, tmp_path / 'forbidden', fails=True)
        assert not (tmp_path / 'forbidden').exists()
        run('author', 'decide', ident, 'approve', '--agents', 'alice,bob', fails=True)
        run('reviewer', 'decide', ident, 'approve', fails=True)
        run('reviewer', 'decide', ident, 'approve', '--agents', 'alice', fails=True)
        write_skill(root, 'New private draft')
        run('author', 'save', root, '--expected-revision', 0, fails=True)
        assert run('author', 'save', root, '--expected-revision', 1)['revision'] == 2
        assert [x['revision'] for x in run('author', 'history', 'sample-skill')] == [2, 1]
        assert run('author', 'profile')['revisions'] == 2
        run('reviewer', 'review-get', ident, tmp_path / 'review.tgz')
        assert b'First revision' in package.unpack((tmp_path / 'review.tgz').read_bytes())['SKILL.md'][0]
        args = ('decide', ident, 'approve', '--agents', 'bob,alice', '--note', 'Private note')
        approved = run('reviewer', *args)
        assert approved['status'] == 'reviewed' and run('reviewer', *args) == approved
        run('reviewer', 'decide', ident, 'reject', '--agents', 'alice,bob', fails=True)
        assert run('operator', 'owners') == ['alice', 'author', 'bob']
        assert run('operator', 'owners', '--after-owner', 'author') == ['bob']
        assert run('operator', 'assigned', '--owner', 'alice') == run('alice', 'assigned')
        assert run('author', 'promotions') == [approved]
        assert run('alice', 'promotions') == []
        assert run('reviewer', 'reviews') == []
        assert RemoteStore(url.rstrip('/'), tokens['alice'])._call('list_skills', include_unreviewed=True) == []
        assert run('ali', 'assigned') == []
        run('ali', 'assigned-get', ident, tmp_path / 'forbidden', fails=True)
        run('ali', 'assigned', '--owner', 'alice', fails=True)
        assert not (tmp_path / 'forbidden').exists()
        duplicate = run('operator', 'submit', 'sample-skill', 2, '1.0.0', '--owner', 'author', '--agents', 'bob')
        for user in ('operator', 'reviewer'):
            run(user, 'decide', duplicate['id'], 'approve', '--agents', 'bob', fails=True)
        run('reviewer', 'decide', duplicate['id'], 'reject', '--agents', 'bob')
        bad = run('operator', 'submit', 'sample-skill', 2, '2.0.0', '--owner', 'author', '--agents', 'ali')
        run('operator', 'decide', bad['id'], 'approve', '--agents', 'ali', fails=True)
        run('reviewer', 'decide', bad['id'], 'reject', '--agents', 'ali')
        assert run('ali', 'assigned') == []
        run('ali', 'assigned-get', bad['id'], tmp_path / 'forbidden', fails=True)
        global_ticket = run('author', 'submit', 'sample-skill', 2, '2.0.0')
        run('reviewer', 'decide', global_ticket['id'], 'approve', '--agents', 'alice', fails=True)
    # Python rollback sees only the separate global ticket.
    reviewer = AgentLibrary(store, {'actor': 'reviewer', 'kind': 'human', 'authenticated': True})
    assert [x['id'] for x in reviewer.tracked_reviews()] == [global_ticket['id']]
    with browser_server(store.root) as url:
        for user in ('alice', 'bob'):
            assert run(user, 'profile')['assigned'] == 1
            assigned, = run(user, 'assigned')
            assert set(assigned) == {'id', 'digest', 'version', 'name', 'decided_at'}
            assert assigned['digest'] == first['digest'] and assigned['id'] == ident
            assert run(user, 'assigned', '--after-id', ident) == []
            run(user, 'assigned-get', ident, tmp_path / user)
            assert (tmp_path / user).read_bytes() == (tmp_path / 'review.tgz').read_bytes()
            assert (tmp_path / user).stat().st_mode & 0o077 == 0
        assert run('alice', 'list') == []
        run('reviewer', 'decide', global_ticket['id'], 'approve')
        for user in ('alice', 'bob', 'ali'):
            rows = RemoteStore(url.rstrip('/'), tokens[user])._call('list_skills')
            assert rows[0]['name'] == 'sample-skill'
            assert [v['version'] for v in rows[0]['versions']] == ['2.0.0']


def test_profile_browser_approval(registry, tmp_path, browser_server):
    browser_api = pytest.importorskip('playwright.sync_api')
    store, tokens = registry
    root = tmp_path / 'sample-skill'
    write_skill(root, 'Immutable browser review')
    with browser_server(store.root) as url, browser_api.sync_playwright() as pw:
        first = cli(url, tokens['author'], 'save', root, '--expected-revision', 0)
        browser = pw.chromium.launch(executable_path=os.getenv('SKILLSTORE_TEST_CHROMIUM'))

        def connect(user, section='Agent skills'):
            page = browser.new_page(viewport={'width': 1280, 'height': 900})
            page.set_default_timeout(5000)
            page.goto(url)
            page.get_by_label('Skillstore access token').fill(tokens[user])
            page.get_by_role('button', name='Connect', exact=True).click()
            page.get_by_role('button', name=section, exact=True).click()
            if section == 'Agent skills':
                page.get_by_role('heading', name=f'Agent profile · {user}').wait_for()
            return page

        author = connect('author')
        author.get_by_role('button', name='Show revisions').click()
        label = 'Submit for selected agents'
        author.locator('summary', has_text=label).click()
        form = author.locator('form.tracked-submit').filter(has_text=label)
        form.get_by_label('Selected release version').fill('1.0.0')
        form.get_by_label('Agent IDs, separated by commas').fill('alice,')
        form.get_by_label('Confirm this registry change').check()
        form.get_by_role('button', name=label).click()
        form.get_by_text('Empty entries are not allowed.', exact=False).wait_for()
        assert cli(url, tokens['reviewer'], 'reviews') == []
        form.get_by_label('Agent IDs, separated by commas').fill('alice')
        form.get_by_label('Confirm this registry change').check()
        form.get_by_role('button', name=label).click()
        form.get_by_text('pending independent review', exact=False).wait_for()
        author.locator('summary', has_text='Promotion history').click()
        author.get_by_text('Selected agents · alice', exact=True).wait_for()

        review = connect('reviewer', 'Agent revision review')
        review.get_by_text('Selected agents · alice', exact=True).wait_for()
        review.get_by_role('button', name='Open agent review').click()
        dialog = review.get_by_role('dialog')
        dialog.get_by_text('Selected agents · alice', exact=True).wait_for()
        assert dialog.locator('summary', has_text='Approve and publish globally').count() == 0
        dialog.locator('summary', has_text='Read skill instructions').click()
        dialog.get_by_text('Immutable browser review', exact=True).first.wait_for()
        label = 'Approve for selected agents'
        dialog.locator('summary', has_text=label).click()
        dialog.locator('form').filter(has_text=label).get_by_label('Confirm this registry change').check()
        dialog.get_by_role('button', name=label).click()
        review.get_by_text('Review decision recorded.', exact=True).wait_for()

        alice = connect('alice')
        alice.locator('summary', has_text='Approved for this agent (1)').click()
        alice.get_by_text(first['digest'], exact=True).wait_for()
        with alice.expect_download() as pending:
            alice.get_by_role('button', name='Download approved package').click()
        artifact = pending.value.path()
        assert b'Immutable browser review' in package.unpack(artifact.read_bytes())['SKILL.md'][0]
        alice.get_by_label('Skill package (.tar.gz)').set_input_files({
            'name': 'sample-skill.tar.gz', 'mimeType': 'application/gzip', 'buffer': artifact.read_bytes(),
        })
        alice.get_by_role('button', name='Save private revision').click()
        alice.get_by_text('Saved sample-skill, revision 1.', exact=True).wait_for()
        assert cli(url, tokens['alice'], 'list')[0]['digest'] == first['digest']
        peer = connect('ali')
        peer.locator('summary', has_text='Approved for this agent (0)').click()
        peer.get_by_text('No selected releases yet.').wait_for()
        assert first['digest'] not in peer.locator('body').inner_text()
        browser.close()


def test_selected_review_revalidates_digest_and_audience(registry, tmp_path, browser_server):
    store, tokens = registry
    root = tmp_path / 'sample-skill'
    write_skill(root, 'Original')
    with browser_server(store.root) as url:
        cli(url, tokens['author'], 'save', root, '--expected-revision', 0)
        ticket = cli(url, tokens['author'], 'submit', 'sample-skill', 1, '1.0.0', '--agents', 'alice')
        with sqlite3.connect(store.root / 'agent-library' / 'library.sqlite3') as db:
            db.execute("UPDATE revisions SET digest='invalid'")
        cli(url, tokens['reviewer'], 'decide', ticket['id'], 'approve', '--agents', 'alice', fails=True)
        assert cli(url, tokens['reviewer'], 'reviews') == [ticket]
        assert cli(url, tokens['alice'], 'assigned') == []
        with sqlite3.connect(store.root / 'agent-library' / 'library.sqlite3') as db:
            db.execute("UPDATE revisions SET digest=?", (ticket['digest'],))
            db.execute("UPDATE selected_submissions SET agents=?", (json.dumps(['bob']),))
        cli(url, tokens['reviewer'], 'decide', ticket['id'], 'approve', '--agents', 'alice', fails=True)
        assert cli(url, tokens['bob'], 'assigned') == []


def test_managed_assignment_then_global_update(registry, tmp_path, browser_server):
    store, tokens = registry
    root = tmp_path / 'sample-skill'
    target = tmp_path / 'skills'
    live = target / 'sample-skill' / 'SKILL.md'
    write_skill(root, 'First private revision')

    def run(user, *args, fails=False, location=None):
        p = subprocess.run([NATIVE, '--store', location or url.rstrip('/'), *map(str, args), '--target', target],
                           env={**os.environ, 'SKILLSTORE_TOKEN': tokens[user]}, timeout=10,
                           capture_output=True, text=True)
        if fails:
            assert p.returncode != 0
            return
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)

    with browser_server(store.root) as url:
        saved = cli(url, tokens['author'], 'save', root, '--expected-revision', 0)
        ticket = cli(url, tokens['author'], 'submit', 'sample-skill', 1, '1.0.0', '--agents', 'alice,future')
        ident = ticket['id']
        selected = ('sample-skill', '--assigned', ident)
        run('alice', 'install', *selected, fails=True)
        cli(url, tokens['reviewer'], 'decide', ident, 'approve', '--agents', 'alice,future', '--note', 'Private')
        write_skill(root, 'Second global revision')
        cli(url, tokens['author'], 'save', root, '--expected-revision', 1)
    tokens['future'] = add_token(store.root, 'future', 'agent')
    with browser_server(store.root) as url:
        for command in ('preview', 'install'):
            run('bob', command, *selected, fails=True)
            run('alice', command, *selected, '--version', '1.0.0', fails=True)
            run('alice', command, 'other', '--assigned', ident, fails=True)
            run('alice', command, *selected, location=store.root, fails=True)
        assert not live.exists()
        preview = run('future', 'preview', *selected)['release']
        assert not live.exists()
        assert preview['provenance'] == {'type': 'assignment', 'id': ident}
        assert preview['digest'] == preview['review']['digest_reviewed'] == saved['digest']
        assert set(preview['review']) == {'digest_reviewed', 'decided_at'}
        receipt = run('future', 'install', *selected)
        assert receipt == run('future', 'install', *selected)
        original = live.read_bytes()
        assert b'First private revision' in original
        session = run('future', 'session-begin', 'working')
        run('future', 'install', *selected, fails=True)
        run('future', 'session-end', session['session'])
        live.write_bytes(original + b'Local change')
        run('future', 'install', *selected, fails=True)
        assert live.read_bytes() == original + b'Local change'
        live.write_bytes(original)
        publication = cli(url, tokens['author'], 'submit', 'sample-skill', 2, '2.0.0')
        cli(url, tokens['reviewer'], 'decide', publication['id'], 'approve')
        # No fallback to an available global release for an unauthorized assignment.
        run('bob', 'install', *selected, fails=True)
        assert live.read_bytes() == original
        upgraded = run('future', 'install', 'sample-skill', '--version', '2.0.0')
        assert upgraded['history'][0]['receipt']['provenance'] == receipt['provenance']
        assert b'Second global revision' in live.read_bytes()
    restored = run('future', 'rollback', 'sample-skill', '1.0.0', location=store.root)
    assert restored['provenance'] == receipt['provenance']
    assert live.read_bytes() == original
    # The legacy client can still recover the global receipt and return to
    # the assignment without reaching the registry or learning other agents.
    previous = Installation(target).rollback('sample-skill', '2.0.0')
    assert previous['digest'] == upgraded['digest']
    assert Installation(target).rollback('sample-skill', '1.0.0')['provenance'] == receipt['provenance']
    assert live.read_bytes() == original


def test_offline_rollback_selects_digest_for_shared_version(registry, tmp_path, browser_server):
    store, tokens = registry
    root = tmp_path / 'sample-skill'
    target = tmp_path / 'skills'
    live = target / 'sample-skill' / 'SKILL.md'

    def command(*args, fails=False):
        p = subprocess.run([NATIVE, '--store', url.rstrip('/'), *args, '--target', target],
                           env={**os.environ, 'SKILLSTORE_TOKEN': tokens['alice']},
                           capture_output=True, text=True, timeout=10)
        if fails:
            assert p.returncode != 0
            return p.stderr
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)

    with browser_server(store.root) as url:
        def deploy(n, version, text, *audience):
            write_skill(root, text)
            cli(url, tokens['author'], 'save', root, '--expected-revision', n - 1)
            ticket = cli(url, tokens['author'], 'submit', root.name, n, version, *audience)
            cli(url, tokens['reviewer'], 'decide', ticket['id'], 'approve', *audience)
            selector = ('--assigned', ticket['id']) if audience else ('--version', version)
            return command('install', root.name, *selector)

        private = deploy(1, '1.0.0', 'Alice only', '--agents', 'alice')
        shared = deploy(2, '1.0.0', 'Global')
        latest = deploy(3, '2.0.0', 'Next')
        assert private['digest'] != shared['digest']

    # No registry is running. A missing or unknown selector must leave the
    # original installation and its history untouched.
    args = ('rollback', root.name, '1.0.0')
    unknown = 'sha256:' + '0' * 64
    before = command('status')
    assert '--digest' in command(*args, fails=True)
    command(*args, '--digest', unknown, fails=True)
    command(*args, '--digest', private['digest'][:16], fails=True)
    legacy = Installation(target)
    with pytest.raises(Conflict, match='digest'):
        legacy.rollback(root.name, '1.0.0')
    with pytest.raises(NotFound):
        legacy.rollback(root.name, '1.0.0', digest=unknown)
    assert command('status') == before
    assert live.read_bytes() == (root / 'SKILL.md').read_bytes()
    for receipt, label in [(private, b'Alice only'), (shared, b'Global')]:
        selected = command(*args, '--digest', receipt['digest'])
        assert selected['provenance'] == receipt['provenance']
        assert selected['digest'] == receipt['digest'] and label in live.read_bytes()
    assert legacy.rollback(root.name, '1.0.0', digest=private['digest'])['digest'] == private['digest']
    assert command('rollback', root.name, '2.0.0')['digest'] == latest['digest']
    assert '--digest' in command(*args, fails=True)
    requests = [
        {'jsonrpc': '2.0', 'id': i, 'method': 'tools/call',
         'params': {'name': 'skillstore_rollback',
                    'arguments': {'name': root.name, 'version': '1.0.0', **extra}}}
        for i, extra in enumerate([{}, {'digest': unknown}, {'digest': shared['digest']}])
    ]
    from rust.tests.parity import native_stdio_session

    rows = native_stdio_session([NATIVE, '--store', url.rstrip('/'), 'mcp', '--target', target], requests)
    replies = [row['result'] for row in rows]
    assert [row['isError'] for row in replies] == [True, True, False]
    assert json.loads(replies[2]['content'][0]['text'])['digest'] == shared['digest']
