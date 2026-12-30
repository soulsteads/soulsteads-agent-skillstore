"""Shared Skillstore UI journeys against either registry implementation."""
import base64
import json
import os
import tomllib
import urllib.request

import pytest
import yaml

from skillstore import package, web
from skillstore.remote import RemoteStore
from skillstore.server import add_token
from skillstore.store import LocalStore, make_actor

REPORT = dict(runtime='hermes-profile', backup=True, catalog_updates=True, groups=['docs'],
              saved=1, updated=1, unchanged=0, blocked=0, pending=1)


def example(name, body):
    content = f'---\nname: {name}\ndescription: Write project documentation.\n---\n\n{body}\n'
    return {'SKILL.md': (content.encode(), False)}


@pytest.fixture
def workspace(tmp_path, browser_server):
    root = tmp_path / 'registry'
    store = LocalStore.init(root, ['reviewer'])
    auth = {name: add_token(root, name, 'agent') for name in ['atlas', 'piper', 'harness']}
    auth['admin'] = add_token(root, 'admin', tracked_operator=True)
    auth['reviewer'] = add_token(root, 'reviewer')
    with browser_server(root) as url:
        users = {name: RemoteStore(url, token)._call for name, token in auth.items()}
        users['atlas']('tracked_save', expected_revision=0, package_b64=base64.b64encode(package.pack(example('write-docs', 'first'))).decode())
        users['atlas']('tracked_sync_report', owner='atlas', summary=REPORT)
        yield store, url, users, auth


def test_all_served_assets_identical_to_shared_package(workspace):
    _, url, _, _ = workspace
    for route, (file, content_type) in web.ASSETS.items():
        with urllib.request.urlopen(url.rstrip('/') + route, timeout=5) as response:
            assert response.read() == web.asset_bytes(file)
            assert response.headers.get_content_type() == content_type
            assert response.headers['Cache-Control'] == 'no-store'
            assert "script-src 'self'" in response.headers['Content-Security-Policy']


@pytest.fixture
def page(workspace):
    api = pytest.importorskip('playwright.sync_api')
    with api.sync_playwright() as pw, pw.chromium.launch(
            executable_path=os.getenv('SKILLSTORE_TEST_SANDBOX_CHROMIUM') or os.getenv('SKILLSTORE_TEST_CHROMIUM'),
            chromium_sandbox=True) as browser:
        page = browser.new_page(viewport={'width': 1280, 'height': 800})
        page.set_default_timeout(6000)
        problems = []
        page.on('pageerror', lambda error: problems.append(str(error)))
        page.goto(workspace[1])
        yield page
        assert not problems


def login(page, token):
    page.locator('#token').fill(token)
    page.locator('#submit').click()
    page.locator('#connect-panel').wait_for(state='hidden')


def fits(page):
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert page.evaluate('[...document.querySelectorAll("dialog[open]")].every(d => d.scrollWidth <= d.clientWidth+1)')


def click(scope, name):
    scope.get_by_role('button', name=name, exact=True).click()


@pytest.mark.parametrize('client', ['python'] + (['rust'] if os.getenv('SKILLSTORE_SYNC_BINARY') else []))
def test_generated_nonroot_manual_pass(workspace, page, tmp_path, client):
    import shutil
    import subprocess
    import sys
    from pathlib import Path

    _, url, users, auth = workspace
    home = tmp_path / 'agent-home'
    home.mkdir(mode=0o700)
    suite = home / '.soulsteads'
    suite.mkdir(mode=0o700)
    bin_dir = suite / 'bin'
    bin_dir.mkdir(mode=0o700)
    executable = bin_dir / 'soulsteads-skillstore'
    if client == 'rust':
        shutil.copy2(os.environ['SKILLSTORE_SYNC_BINARY'], executable)
    else:
        source = Path(__file__).resolve().parents[1] / 'src'
        executable.write_text(f'#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(source)!r})\n'
                              'from skillstore.cli import main\nraise SystemExit(main())\n')
    executable.chmod(0o700)
    config_dir = suite / 'skillstore'
    config_dir.mkdir(mode=0o700)
    token = config_dir / 'harness.token'
    token.write_text(auth['harness'] + '\n')
    token.chmod(0o600)
    profile = home / 'profile'
    profile.mkdir(mode=0o700)
    package.write_tree(example('local-guide', 'Private test instructions'), profile / 'skills/local-guide')

    login(page, auth['admin'])
    click(page, 'Agent skills')
    page.get_by_label('Agent ID', exact=True).fill('harness')
    click(page, 'Open library')
    click(page, 'Set up sync')
    dialog = page.get_by_role('dialog')
    dialog.get_by_label('Generate for').select_option('pass')
    dialog.get_by_label('Agent runtime').select_option('hermes-profile')
    for label, value in [('Registry URL', url), ('Agent profile directory', profile),
                         ('Skillstore executable', executable), ('Private token file path', token)]:
        dialog.get_by_label(label).fill(str(value))
    click(dialog, 'Generate sync request')
    request = json.loads(dialog.locator('.snippet pre').inner_text())
    assert request['owner'] == 'harness' and request['executable'] == str(executable)
    assert request['token_file'] == str(token)
    assert auth['harness'] not in json.dumps(request)
    result = subprocess.run([str(executable), 'auto-sync'], input=json.dumps(request),
                            cwd=home, env={**os.environ, 'HOME': str(home)},
                            text=True, capture_output=True, timeout=30)
    assert auth['harness'] not in result.stdout + result.stderr
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['skills']['local-guide']['status'] == 'saved'
    assert users['harness']('tracked_history', name='local-guide')[0]['revision'] == 1
    assert not users['reviewer']('tracked_reviews')


@pytest.mark.parametrize('width', [320, 1280])
def test_directory_configuration_and_group_controls(workspace, page, width, reveal_sections):
    from playwright.sync_api import expect
    _, url, users, auth = workspace
    page.set_viewport_size({'width':width, 'height':800})
    login(page, auth['admin'])
    reveal_sections(page)
    click(page, 'Agent skills')
    expect(page.locator('.agent-row')).to_have_count(3)
    fits(page)
    page.get_by_label('Agent ID', exact=True).fill('hermes')
    expect(page.locator('.agent-row')).to_have_count(1)
    expect(page.locator('.agent-stats strong')).to_have_text('1 skill · 1 revision')
    expect(page.get_by_text('0 approved assignments', exact=True)).to_be_visible()
    click(page, 'Open library')
    expect(page.locator('.profile-summary')).to_contain_text('1 private skill · 1 saved revision')
    expect(page.locator('.profile-summary')).to_contain_text('1 awaiting review at last sync')
    expect(page.locator('.private-list')).to_contain_text('write-docs')
    page.get_by_label('Filter private skills').fill('nothing')
    expect(page.get_by_text('No loaded private skills match this filter.')).to_be_visible()
    page.get_by_label('Filter private skills').fill('docs')
    click(page, 'Set up sync')
    dialog = page.get_by_role('dialog')
    form = dialog.locator('form')
    executable = form.get_by_label('Skillstore executable')
    token_file = form.get_by_label('Private token file path')
    expect(executable).to_have_value('')
    expect(token_file).to_have_value('')
    click(form, 'Generate configuration')
    expect(dialog.locator('.snippet')).to_have_count(0)
    executable.fill('/home/agent/.soulsteads/bin/soulsteads-skillstore')
    token_file.fill('/home/agent/.soulsteads/skillstore/atlas.token')
    form.get_by_label('Registry URL').fill('http://example.org')
    click(form, 'Generate configuration')
    expect(form.get_by_role('alert')).to_contain_text('HTTPS')
    form.get_by_label('Registry URL').fill(url)
    form.get_by_label('Sync timeout in seconds').fill('42')
    request_timeout = form.get_by_label('Registry request timeout in seconds')
    expect(request_timeout).to_have_value('10')
    request_timeout.fill('61')
    click(form, 'Generate configuration')
    expect(dialog.locator('.snippet')).to_have_count(0)
    request_timeout.fill('17')
    form.get_by_label('Apply sync to').select_option('include')
    form.get_by_label('Skill names, separated by commas').fill('write-docs, write-docs')
    click(form, 'Generate configuration')
    expect(form.get_by_role('alert')).to_contain_text('distinct skill names')
    form.get_by_label('Skill names, separated by commas').fill('write-docs, handbook')
    for runtime in ('hermes-profile', 'openclaw-workspace', 'openclaw-profile', 'harness-profile'):
        form.get_by_label('Agent runtime').select_option(runtime)
        click(form, 'Generate configuration')
        command, *plugin, config = dialog.locator('.snippet pre').all_text_contents()
        if runtime.startswith('harness'):
            assert not plugin
        else:
            assert len(plugin) == 1 and ' sync-plugin ' + runtime.split('-')[0] in plugin[0]
        assert "--kind agent token 'atlas'" in command
        if runtime.startswith('hermes'):
            settings = yaml.safe_load(config)['plugins']['entries']['skillstore-sync']['settings']
            assert settings['auto_sync'] is True
        elif runtime.startswith('openclaw'):
            settings, = json.loads(config)['plugins']['entries']['skillstore-sync']['config']['bindings']
            assert settings['scope'] == runtime.split('-')[1] and settings['agent'] == 'main'
        else:
            parsed = tomllib.loads(config)
            assert parsed['agent']['id'] == 'atlas'
            settings = parsed['skills']['sync']
            assert settings['root_index'] == 0
        assert settings['registry'] == url.rstrip('/')
        assert settings['token_file'] == '/home/agent/.soulsteads/skillstore/atlas.token'
        assert settings['executable'] == '/home/agent/.soulsteads/bin/soulsteads-skillstore'
        policy = settings.get('profile_sync', settings)
        assert policy['backup'] and policy['catalog_updates'] and policy['groups'] == ['docs']
        assert policy['request_timeout_secs'] == 17
        assert policy['include'] == ['write-docs', 'handbook'] and settings['timeout_secs'] == 42
        if not runtime.startswith('harness'):
            assert settings['interval_minutes'] == (60 if runtime.startswith('hermes') else 1)
        fits(page)
    form.get_by_label('Generate for').select_option('pass')
    form.get_by_label('Agent runtime').select_option('openclaw-workspace')
    form.get_by_label('Agent profile directory').fill('/srv/claw')
    form.get_by_label('OpenClaw workspace directory').fill('/srv/claw/agents/atlas')
    click(form, 'Generate sync request')
    manual = json.loads(dialog.locator('.snippet pre').inner_text())
    assert manual['profile'] == '/srv/claw' and manual['root'] == '/srv/claw/agents/atlas'
    assert manual['state_dir'] == '/srv/claw/skillstore-sync/atlas'
    assert manual['scope'] == 'openclaw-workspace' and manual['profile_sync']['groups'] == ['docs']
    assert manual['profile_sync']['request_timeout_secs'] == 17
    fits(page)
    form.get_by_label('Generate for').select_option('preview')
    expect(request_timeout).to_be_hidden()
    click(form, 'Generate preview request')
    preview = json.loads(dialog.locator('.snippet pre').inner_text())
    assert preview['preview'] is True
    assert preview['profile_sync'] == dict(backup=True, include=['write-docs', 'handbook'])
    assert 'auto-sync --preview' in dialog.inner_text()
    fits(page)
    form.get_by_label('Generate for').select_option('pass')
    form.get_by_label('Private token file path').fill('/srv/claw/agents/atlas/skills/demo/token')
    click(form, 'Generate sync request')
    expect(form.get_by_role('alert')).to_contain_text('Keep the skills tree')
    expect(dialog.locator('.snippet')).to_have_count(0)
    assert all(token not in dialog.inner_text() for token in auth.values())
    assert page.evaluate('localStorage.length') == 0
    click(dialog, 'Close')
    click(page, 'Manage groups')
    click(page, 'Create sync group')
    dialog.get_by_label('Group ID').fill('docs')
    dialog.get_by_label('Publisher', exact=True).fill('atlas')
    dialog.get_by_text('Choose registered recipients').click()
    click(dialog, 'piper')
    dialog.get_by_text('Choose from the publisher’s library').click()
    click(dialog, 'write-docs')
    expect(dialog.get_by_text('1 skill · 1 recipient', exact=True)).to_be_visible()
    fits(page)
    click(dialog, 'Create sync group')
    assert users['admin']('tracked_groups') == []
    confirm = dialog.get_by_label('Confirm publisher, recipients and skills')
    confirm.check()
    click(dialog, 'Create sync group')
    expect(page.locator('#status')).to_have_text('Group docs saved.')
    group, = users['admin']('tracked_groups')
    assert group['skills'] == ['write-docs'] and group['agents'] == ['piper']
    users['atlas']('tracked_sync_exchange', owner='atlas', groups=['docs'], heads={'write-docs': 1})
    page.get_by_text('Check setup and approvals').click()
    expect(page.locator('.delivery')).to_contain_text('Revision 1 · pending')
    expect(page.locator('.delivery')).to_contain_text('Group enabled')
    review, = users['reviewer']('tracked_reviews')
    users['reviewer']('tracked_decide_selected', id=review['id'], agents=['piper'], decision='approve')
    click(page, 'Refresh delivery status')
    expect(page.locator('.confirmations')).to_contain_text('0 of 1 confirmed revision 1')
    users['piper']('tracked_sync_report', owner='piper', summary=REPORT | dict(confirmed=[review['id']]))
    click(page, 'Refresh delivery status')
    page.get_by_text('1 of 1 confirmed revision 1').click()
    expect(page.locator('.confirmations .delivery-row')).to_contain_text('Confirmed')
    expect(page.locator('.confirmations .delivery-row')).to_contain_text('piper')
    assert review['id'] not in page.locator('.delivery').inner_text()
    fits(page)
    click(page, 'Edit group')
    dialog.get_by_label('Recipient IDs, separated by commas').fill('harness, piper')
    expect(dialog.get_by_text('1 skill · 2 recipients', exact=True)).to_be_visible()
    confirm.check()
    click(dialog, 'Edit group')
    expect(page.locator('.group-card')).to_contain_text('harness')
    changed, = users['admin']('tracked_groups')
    assert changed['generation'] != group['generation']
    # A stale browser must not be able to overwrite a newer change.
    click(page, 'Delete group')
    users['admin']('tracked_group_save', id='docs', publisher='atlas', agents=['harness'], skills=['write-docs'],
                   expected_generation=changed['generation'])
    dialog.get_by_label('Confirm group deletion').check()
    click(dialog, 'Delete group')
    expect(dialog.get_by_role('alert')).to_contain_text('group changed')
    click(dialog, 'Close')
    click(page, 'Refresh groups')
    expect(page.locator('.group-card')).not_to_contain_text('piper')
    click(page, 'Delete group')
    dialog.get_by_label('Confirm group deletion').check()
    click(dialog, 'Delete group')
    expect(page.get_by_text('No sync groups yet')).to_be_visible()
    assert users['admin']('tracked_groups') == []
    click(page, 'Disconnect')
    for user in ['atlas', 'reviewer']:
        login(page, auth[user])
        reveal_sections(page)
        expect(page.locator('[data-section="groups"]')).to_be_hidden()
        if user == 'atlas':
            click(page, 'Agent skills')
            expect(page.locator('.sync-report')).to_contain_text('1 awaiting review')
            expect(page.locator('#view')).not_to_contain_text('piper')
        click(page, 'Disconnect')


@pytest.mark.parametrize('width', [320, 1280])
def test_agent_report_guidance_and_refresh(workspace, page, width, reveal_sections):
    from playwright.sync_api import expect
    _, _, users, auth = workspace
    page.set_viewport_size({'width': width, 'height': 800})
    report = REPORT | dict(skipped=4, blocked=3, issues={'remote-drift': 2, 'local-edits': 1})
    users['atlas']('tracked_sync_report', owner='atlas', summary=report)
    requests = []
    page.on('request', lambda r: requests.append(r) if r.url.endswith('sync-issues.json') else None)
    login(page, auth['admin'])
    reveal_sections(page)
    click(page, 'Agent skills')
    status = page.get_by_label('Sync status')
    status.select_option('old')
    expect(page.locator('.agent-row')).to_have_count(0)
    status.select_option('blocked')
    expect(page.locator('.agent-row')).to_have_count(1)
    click(page, 'Open library')
    card = page.locator('.sync-report')
    expect(card).to_contain_text('4 skipped')
    expect(card).to_contain_text('3 blocked')
    assert not requests
    card.get_by_text('Why sync was blocked').click()
    expect(card.locator('dt')).to_have_text(['Private history changed2', 'Local changes1'])
    expect(card).to_contain_text('use the resume request')
    expect(card).to_contain_text('Save any local work')
    request, = requests
    assert 'authorization' not in request.all_headers()
    assert all(token not in card.inner_text() for token in auth.values())
    fits(page)
    users['atlas']('tracked_sync_report', owner='atlas', summary=REPORT)
    click(page, 'Refresh sync report')
    expect(card).to_contain_text('1 awaiting review')
    expect(card.locator('.sync-reasons')).to_have_count(0)
    expect(card).not_to_contain_text('skipped')


def test_display_preferences_bookmarks_comparison_and_activity(workspace, page):
    from playwright.sync_api import expect
    store, _, _, auth = workspace
    for idx in range(14):
        name = f'document-{idx:02}'
        for revision in range(1, 4 if idx == 0 else 2):
            store.submit(package.pack(example(name, f'Unique revision {revision}')),
                         f'{revision}.0.0', make_actor('atlas'))
            store.review(name, f'{revision}.0.0', 'approve', make_actor('reviewer'))
    login(page, auth['reviewer'])
    expect(page.locator('.library-card')).to_have_count(12)
    click(page, 'Next')
    expect(page.locator('.library-card')).to_have_count(2)
    click(page, 'Previous')
    click(page, 'Bookmark document-00 for this session')
    page.get_by_label('Release state').select_option('pins')
    expect(page.locator('.library-card')).to_have_count(1)
    click(page, 'List view')
    click(page, 'View skill')
    page.get_by_text('Compare any two releases').click()
    page.get_by_label('Compare from').select_option('1.0.0')
    page.get_by_role('combobox', name='Compare to', exact=True).select_option('3.0.0')
    click(page, 'Compare versions')
    expect(page.locator('.diff .plus')).to_contain_text('Unique revision 3')
    expect(page.locator('.diff .minus')).to_contain_text('Unique revision 1')
    click(page.get_by_role('dialog'), 'Close')
    assert page.evaluate('localStorage.length') == 0
    click(page, 'Display settings')
    for label, value in [('Appearance','dark'), ('Spacing','compact'), ('Library layout','list'),
                         ('Results per page','24'), ('Start page','groups')]:
        page.get_by_label(label).select_option(value)
    click(page, 'Save preferences')
    expect(page.locator('html')).to_have_attribute('data-theme','dark')
    assert 'document-00' not in page.evaluate('JSON.stringify(localStorage)')
    page.reload()
    # No operator privileges. Fallback to the catalog, without retaining pins.
    expect(page.locator('.library-card')).to_have_count(14)
    expect(page.locator('.library-results')).to_have_attribute('data-layout', 'list')
    expect(page.get_by_role('button', name='Bookmark document-00 for this session')).to_have_attribute('aria-pressed','false')
    click(page,'Activity')
    page.get_by_label('Subject or skill prefix').fill('document-00')
    click(page,'Load events')
    expect(page.locator('.activity-entry')).to_have_count(6)
    page.get_by_label('Event type').select_option('version.approved')
    expect(page.locator('.activity-entry:visible')).to_have_count(3)
    click(page,'Registry')
    click(page,'Verify registry')
    expect(page.get_by_text('Integrity verified', exact=True)).to_be_visible()
    fits(page)


@pytest.mark.skipif(not os.getenv('SKILLSTORE_TEST_HARNESS'), reason='set SKILLSTORE_TEST_HARNESS and SKILLSTORE_TEST_CLI')
def test_generated_harness_profile_roundtrip(workspace, page, tmp_path):
    """Feed the generated TOML to real executables with an isolated profile."""
    import subprocess
    from skillstore.install import Installation

    store, url, users, auth = workspace
    profile = tmp_path / 'harness'
    profile.mkdir(mode=0o700)
    token = tmp_path / 'harness.token'
    token.write_text(auth['harness'] + '\n')
    token.chmod(0o600)
    root = profile / 'skills'
    package.write_tree(example('local-guide', 'Private instructions'), root / 'local-guide')
    users['admin']('tracked_group_save', id='docs', publisher='atlas', agents=['harness'], skills=['write-docs'])
    users['atlas']('tracked_sync_exchange', owner='atlas', groups=['docs'], heads={'write-docs': 1})
    login(page, auth['admin'])
    click(page, 'Agent skills')
    click(page, 'Manage sync groups')
    click(page, 'Setup instructions')
    dialog = page.get_by_role('dialog')
    dialog.get_by_label('Agent runtime').select_option('harness-profile')
    for label, value in [('Registry agent ID', 'harness'), ('Harness skills directory', root),
                         ('Private token file path', token), ('Skillstore executable', os.environ['SKILLSTORE_TEST_CLI'])]:
        dialog.get_by_label(label).fill(str(value))
    dialog.get_by_label('Harness startup policy').select_option('required')
    dialog.get_by_label('Apply sync to').select_option('exclude')
    dialog.get_by_label('Skill names, separated by commas').fill('local-only')
    package.write_tree(example('local-only', 'Do not upload this'), root / 'local-only')
    click(dialog, 'Generate configuration')
    _, config = dialog.locator('.snippet pre').all_text_contents()
    assert tomllib.loads(config)['skills']['sync']['required'] is True
    cfg = tmp_path / 'agent.toml'
    cfg.write_text(config)
    assert auth['harness'] not in config

    def run(*args):
        completed = subprocess.run([os.environ['SKILLSTORE_TEST_HARNESS'], '--config', str(cfg),
            '--home', str(tmp_path / 'home'), 'skill-sync', *args], cwd=profile, input='',
            text=True, capture_output=True, timeout=30)
        assert auth['harness'] not in completed.stdout + completed.stderr
        assert completed.returncode == 0, (completed.stdout, completed.stderr)
        return json.loads(completed.stdout)

    checked = run('--check')
    assert checked['status'] == 'ready'
    assert checked['profile_sync']['request_timeout_secs'] == 10
    assert not (profile / 'skillstore-sync').exists()
    assert run()['saved'] == 1
    assert not (root / 'write-docs').exists()
    review, = users['reviewer']('tracked_reviews')
    users['reviewer']('tracked_decide_selected', id=review['id'], agents=['harness'], decision='approve')
    for version in ('1.0.0', '2.0.0'):
        store.submit(package.pack(example('public', version)), version, actor=make_actor('publisher'))
        store.review('public', version, 'approve', actor=make_actor('reviewer'))
        if version == '1.0.0':
            Installation(root).install(RemoteStore(url, auth['harness']), 'public')
    assert run()['updated'] == 2
    assert 'first' in (root / 'write-docs/SKILL.md').read_text()
    assert '2.0.0' in (root / 'public/SKILL.md').read_text()
    assert run()['unchanged'] == 3
    assert [row['name'] for row in users['harness']('tracked_list')] == ['local-guide']
    assert users['admin']('tracked_sync_status', owner='harness')['summary']['runtime'] == 'harness-profile'
    click(dialog, 'Close')
    page.get_by_text('Check setup and approvals').click()
    page.get_by_text('1 of 1 confirmed revision 1').click()
    assert 'harness' in page.locator('.confirmations .delivery-row').inner_text()
