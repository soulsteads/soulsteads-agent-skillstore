"""Browser regressions for private Agent skills library behavior."""
import base64
import os
from threading import Thread

import pytest

from skillstore import package as pkg
from skillstore.remote import RemoteStore
from skillstore.server import add_token, make_server
from skillstore.store import LocalStore


def archive(text, name='private-demo'):
    return pkg.pack({'SKILL.md': (
        f'---\nname: {name}\ndescription: Private fixture.\n---\n\n{text}\n'.encode(), False)})


@pytest.fixture
def library_site(tmp_path):
    pytest.importorskip('playwright.sync_api')
    root = tmp_path / 'registry'
    LocalStore.init(root)
    token = add_token(root, 'qa-agent', 'agent')
    with make_server(str(root), quiet=True) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}'
            client = RemoteStore(url, token)
            client._call('tracked_save', expected_revision=0,
                         package_b64=base64.b64encode(archive('revision one')).decode())
            yield url, token, client
        finally:
            server.shutdown()
            thread.join(timeout=5)


def open_library(pw, url, token, init_script=None, wait_skill=True):
    browser = pw.chromium.launch(executable_path=os.getenv('SKILLSTORE_TEST_CHROMIUM'))
    page = browser.new_page()
    page.set_default_timeout(8000)
    if init_script:
        page.add_init_script(init_script)
    page.goto(url)
    page.get_by_label('Skillstore access token').fill(token)
    page.get_by_role('button', name='Connect', exact=True).click()
    page.locator('[data-section="tracked"]').click()
    if wait_skill:
        page.get_by_role('heading', name='private-demo', exact=True).wait_for()
    return browser, page


def skill_card(page):
    return page.locator('article').filter(has=page.get_by_role('heading', name='private-demo', exact=True))


def upload_update(page, content):
    page.get_by_role('button', name='Use current revision for update').click()
    page.get_by_label('Skill package (.tar.gz)').set_input_files({
        'name': 'private-demo.tar.gz', 'mimeType': 'application/gzip', 'buffer': archive(content),
    })
    page.get_by_role('button', name='Save private revision', exact=True).click()


def test_successful_save_keeps_cards_and_offers_read_only_refresh_on_list_failure(library_site):
    from playwright.sync_api import sync_playwright

    url, token, _ = library_site
    with sync_playwright() as pw:
        browser, page = open_library(pw, url, token)
        failed = {'done': False, 'saved': False}

        def fail_followup(route):
            request = route.request
            import json
            method = json.loads(request.post_data or '{}').get('method')
            if method == 'tracked_save':
                failed['saved'] = True
                route.continue_()
            elif method == 'tracked_list' and failed['saved'] and not failed['done']:
                failed['done'] = True
                route.abort()
            else:
                route.continue_()

        page.route('**/v1/rpc', fail_followup)
        upload_update(page, 'revision two')
        page.get_by_role('button', name='Retry library refresh').wait_for()
        assert skill_card(page).get_by_role('heading', name='private-demo').is_visible()
        assert 'Saved private-demo, revision 2' in page.locator('#status').inner_text()
        page.get_by_role('button', name='Retry library refresh').click()
        page.get_by_text('Library refreshed after saving private-demo, revision 2.').wait_for()
        assert skill_card(page).get_by_text('Revision 2', exact=True).is_visible()
        browser.close()


def test_history_head_refresh_updates_restore_base(library_site):
    from playwright.sync_api import sync_playwright

    url, token, client = library_site
    client._call('tracked_save', expected_revision=1,
                 package_b64=base64.b64encode(archive('revision two')).decode())
    with sync_playwright() as pw:
        browser, page = open_library(pw, url, token)
        client._call('tracked_save', expected_revision=2,
                     package_b64=base64.b64encode(archive('revision three')).decode())
        card = skill_card(page)
        card.get_by_role('button', name='Show revisions').click()
        page.get_by_role('heading', name='Revision 3', exact=True).wait_for()
        assert card.get_by_role('paragraph').filter(has_text='Revision 3').is_visible()
        assert card.get_by_text('Restore revision 2 as new saved revision', exact=True).count() == 2
        assert card.get_by_text('Restore revision 1 as new saved revision', exact=True).count() == 2
        browser.close()


def test_restore_disables_same_card_history_refresh_until_archive_finishes(library_site):
    from playwright.sync_api import sync_playwright

    url, token, client = library_site
    client._call('tracked_save', expected_revision=1,
                 package_b64=base64.b64encode(archive('revision two')).decode())
    delay_package = """(() => {
      const original = window.fetch.bind(window);
      window.fetch = async (...args) => {
        const request = args[0] instanceof Request ? args[0] : null;
        const body = request ? await request.clone().text() : (args[1]?.body || '');
        const response = await original(...args);
        if (JSON.parse(body || '{}').method === 'tracked_package')
          await new Promise(resolve => setTimeout(resolve, 1500));
        return response;
      };
    })();"""
    with sync_playwright() as pw:
        browser, page = open_library(pw, url, token, delay_package)
        card = skill_card(page)
        card.get_by_role('button', name='Show revisions').click()
        page.get_by_role('heading', name='Revision 2', exact=True).wait_for()
        restore_action = card.locator('details').filter(has_text='Restore revision 1 as new saved revision')
        restore_action.locator('summary').click()
        restore = restore_action.get_by_role('button', name='Restore revision 1 as new saved revision')
        restore_action.get_by_label('Confirm this registry change').check()
        restore.click()
        assert card.get_by_role('button', name='Show revisions').is_disabled()
        page.wait_for_timeout(200)
        assert card.get_by_role('button', name='Show revisions').is_disabled()
        page.get_by_text('Restored revision 1 as revision 3.').wait_for()
        card.get_by_role('button', name='Show revisions').click(timeout=2000)
        page.get_by_role('heading', name='Revision 3', exact=True).wait_for()
        browser.close()


def test_pending_save_locks_editor_and_card_shortcuts(library_site):
    from playwright.sync_api import sync_playwright

    url, token, _ = library_site
    delay_save = """(() => {
      const original = window.fetch.bind(window);
      window.fetch = async (...args) => {
        const request = args[0] instanceof Request ? args[0] : null;
        const body = request ? await request.clone().text() : (args[1]?.body || '');
        const response = await original(...args);
        if (JSON.parse(body || '{}').method === 'tracked_save')
          await new Promise(resolve => setTimeout(resolve, 1500));
        return response;
      };
    })();"""
    with sync_playwright() as pw:
        browser, page = open_library(pw, url, token, delay_save)
        upload_update(page, 'revision two')
        assert page.get_by_label('Skill package (.tar.gz)').is_disabled()
        assert page.get_by_label('Current revision (0 for a new skill)').is_disabled()
        assert skill_card(page).get_by_role('button', name='Use current revision for update').is_disabled()
        page.get_by_text('Saved private-demo, revision 2.').wait_for()
        browser.close()


def test_operator_can_page_owner_suggestions_and_open_exact_id(tmp_path):
    browser_api = pytest.importorskip('playwright.sync_api')
    from skillstore.agent_library import AgentLibrary

    root = tmp_path / 'registry'
    LocalStore.init(root)
    token = add_token(root, 'qa-operator', tracked_operator=True)
    store = LocalStore(root)
    actor = {'authenticated': True, 'kind': 'human', 'actor': 'qa-operator', 'tracked_operator': True}
    library = AgentLibrary(store, actor)
    with library._db(write=True) as db:
        db.executemany('INSERT INTO revisions VALUES (?, ?, 1, ?, ?, ?, ?, ?)',
            [(f'qa-agent-{i:03}', 'private-demo', f'digest-{i}', 'Private fixture.', 'qa-agent',
              '2026-01-01T00:00:00Z', b'inert') for i in range(1, 202)])
    with make_server(str(root), quiet=True) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}'
            with browser_api.sync_playwright() as pw:
                browser, page = open_library(pw, url, token, wait_skill=False)
                browser_api.expect(page.locator('#tracked-agent-ids option')).to_have_count(200)
                page.get_by_role('button', name='Load more agent IDs').click()
                browser_api.expect(page.locator('#tracked-agent-ids option')).to_have_count(201)
                assert page.locator('#tracked-agent-ids option').last.get_attribute('value') == 'qa-agent-201'
                field = page.get_by_label('Agent ID')
                field.fill('qa-agent-201')
                page.get_by_role('button', name='Open agent library').click()
                page.get_by_role('heading', name='private-demo', exact=True).wait_for()
                assert page.locator('#view').get_by_text('Revision 1', exact=True).is_visible()
                browser.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
