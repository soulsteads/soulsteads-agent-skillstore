import os
import threading

import pytest

from skillstore import package as pkg
from skillstore.server import add_token, make_server
from skillstore.store import LocalStore, make_actor


def test_browser_operator_visual_contract(tmp_path):
    browser_api = pytest.importorskip('playwright.sync_api')
    store = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    files = {'SKILL.md': (b'---\nname: sample-skill\ndescription: A browser test skill.\n---\n# Test skill\n', False)}
    store.submit(pkg.pack(files), '1.0.0', make_actor('author'), {
        'uri': 'https://example.org/skills.git', 'revision': 'test-revision',
    })
    reviewer = add_token(store.root, 'reviewer')
    with make_server(str(store.root), require_token_for_read=True, quiet=True) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            with browser_api.sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.getenv('SKILLSTORE_TEST_CHROMIUM'))
                for width in (320, 390, 1440):
                    page = browser.new_page(viewport={'width': width, 'height': 844}, color_scheme='dark')
                    page.set_default_timeout(5000)
                    page.goto(f'http://127.0.0.1:{server.server_port}/')
                    assert page.locator('header').evaluate("node => getComputedStyle(node).backgroundColor") == 'rgb(20, 33, 58)'
                    assert page.locator('body').evaluate("node => getComputedStyle(node).backgroundColor") == 'rgb(245, 247, 251)'
                    browser_api.expect(page.get_by_role('navigation', name='Registry sections')).not_to_be_visible()
                    page.get_by_label('Skillstore access token').fill(reviewer)
                    page.get_by_role('button', name='Connect', exact=True).click()
                    browser_api.expect(page.get_by_role('heading', name='Skill catalog')).to_be_visible()
                    nav = page.get_by_role('navigation', name='Registry sections')
                    catalog = nav.locator('[data-section="catalog"]')
                    browser_api.expect(catalog).to_have_attribute('aria-pressed', 'true')
                    assert catalog.evaluate("el => getComputedStyle(el).backgroundColor") == 'rgb(238, 237, 255)'
                    nav_box = nav.bounding_box()
                    view_box = page.get_by_role('region', name='Registry content').bounding_box()
                    assert nav_box is not None and view_box is not None
                    if width >= 1024:
                        assert nav_box['x'] + nav_box['width'] < view_box['x']
                        assert nav.evaluate("el => getComputedStyle(el).position") == 'sticky'
                    else:
                        assert nav_box['y'] + nav_box['height'] < view_box['y']
                        assert nav_box['x'] + nav_box['width'] <= width
                    proposals = nav.get_by_role('button', name='Proposals', exact=True)
                    proposals.click()
                    browser_api.expect(proposals).to_have_attribute('aria-pressed', 'true')
                    browser_api.expect(page.get_by_role('heading', name='Proposal queue')).to_be_visible()
                    catalog.click()
                    page.get_by_label('Include unreviewed').check()
                    page.get_by_role('button', name='Apply filters').click()
                    disconnect = page.get_by_role('button', name='Disconnect', exact=True)
                    assert disconnect.is_visible()
                    assert disconnect.evaluate('button => button.getBoundingClientRect().right <= window.innerWidth')
                    for _ in range(20):
                        page.keyboard.press('Tab')
                        if disconnect.evaluate('button => button === document.activeElement'):
                            break
                    else:
                        pytest.fail('Disconnect is not reachable by keyboard')
                    page.get_by_role('button', name='View skill').click()
                    browser_api.expect(page.locator('#detail-title')).to_have_text('sample-skill')
                    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
                    # Wait for the asynchronous detail controls before traversing the modal.
                    browser_api.expect(page.locator('#detail-content summary', has_text='Approve release')).to_be_visible()
                    close = page.locator('#close')
                    for _ in range(20):
                        page.keyboard.press('Tab')
                        if close.evaluate('button => button === document.activeElement'):
                            break
                    else:
                        pytest.fail('Close is not reachable by keyboard')
                    focus = close.evaluate("node => { const style = getComputedStyle(node); return [style.outlineStyle, style.outlineWidth, style.outlineColor]; }")
                    assert focus == ['solid', '3px', 'rgb(67, 56, 202)']
                    page.close()
                browser.close()
        finally:
            server.shutdown()
            worker.join()


def test_browser_review_and_withdraw(tmp_path):
    browser_api = pytest.importorskip('playwright.sync_api')
    store = LocalStore.init(tmp_path / 'registry', ['reviewer'])
    files = {'SKILL.md': (b'---\nname: sample-skill\ndescription: A browser test skill.\n---\n# Test skill\n', False)}
    store.submit(pkg.pack(files), '1.0.0', make_actor('author'), {
        'uri': 'https://example.org/skills.git', 'revision': 'test-revision',
    })
    reviewer = add_token(store.root, 'reviewer')
    reader = add_token(store.root, 'reader')
    with make_server(str(store.root), require_token_for_read=True, quiet=True) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            with browser_api.sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.getenv('SKILLSTORE_TEST_CHROMIUM'))
                page = browser.new_page(viewport={'width': 390, 'height': 844})
                page.set_default_timeout(5000)
                page.goto(f'http://127.0.0.1:{server.server_port}/')

                def pending(token):
                    page.get_by_label('Skillstore access token').fill(token)
                    page.get_by_role('button', name='Connect', exact=True).click()
                    page.get_by_label('Include unreviewed').check()
                    page.get_by_role('button', name='Apply filters').click()
                    page.get_by_role('button', name='View skill').click()
                    page.locator('summary', has_text='Approve release').click()
                    return page.locator('details[open]')

                form = pending(reader)
                form.get_by_label('Confirm this registry change').check()
                form.get_by_role('button', name='Approve release').click()
                browser_api.expect(page.locator('#detail-status')).to_contain_text('Access denied')
                assert store.release('sample-skill', '1.0.0')['status'] == 'pending'
                page.get_by_role('button', name='Close', exact=True).click()
                page.get_by_role('button', name='Disconnect').click()

                form = pending(reviewer)
                form.get_by_role('button', name='Approve release').click()
                assert store.release('sample-skill', '1.0.0')['status'] == 'pending'
                form.get_by_label('Confirm this registry change').check()
                form.get_by_role('button', name='Approve release').click()
                browser_api.expect(page.locator('#status')).to_have_text('Registry updated.')
                assert store.release('sample-skill', '1.0.0')['status'] == 'reviewed'
                proposed = {'SKILL.md': (files['SKILL.md'][0] + b'\nProposed clarification.\n', False)}
                proposal = store.propose(pkg.pack(proposed), 'sample-skill', make_actor('author'), 'Test change')
                page.get_by_role('button', name='Proposals', exact=True).click()
                page.get_by_role('button', name='Review proposal').click()
                page.get_by_role('button', name='Show proposed changes').click()
                browser_api.expect(page.locator('#detail-content pre').last).to_contain_text('Proposed clarification.')
                page.locator('summary', has_text='Reject proposal').click()
                form = page.locator('details[open]')
                form.get_by_label('Confirm this registry change').check()
                form.get_by_role('button', name='Reject proposal').click()
                browser_api.expect(page.locator('#status')).to_have_text('Registry updated.')
                assert store.proposal(proposal['id'])['status'] == 'rejected'
                page.get_by_role('navigation', name='Registry sections').locator('[data-section="catalog"]').click()
                page.get_by_role('button', name='View skill').click()
                page.locator('summary', has_text='Withdraw release').click()
                form = page.locator('details[open]')
                form.get_by_label('Reason').fill('Browser test rollback')
                form.get_by_label('Confirm this registry change').check()
                form.get_by_role('button', name='Withdraw release').click()
                browser_api.expect(page.locator('#status')).to_have_text('Registry updated.')
                assert store.release('sample-skill', '1.0.0')['status'] == 'withdrawn'
                assert page.evaluate('Object.keys(localStorage).length + Object.keys(sessionStorage).length') == 0
                browser.close()
        finally:
            server.shutdown()
            worker.join()
