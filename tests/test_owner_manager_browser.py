"""Actual Manager ticket and owner-session coexistence on an isolated registry."""

import os
import socket
import pytest
from skillstore.server import add_token
from test_manager_launch import (
    registry,
    launch_path,
    manager_page,
    serve,
    issue,
    ORIGIN,
    SOCKET,
    REDEEM,
)

pytestmark = pytest.mark.skipif(
    not hasattr(socket, "SO_PEERCRED"), reason="Linux peer credentials"
)


def test_owner_and_manager_sessions_keep_explicit_tab_identity(registry, launch_path):
    api = pytest.importorskip("playwright.sync_api")
    from skillstore.owner_enrollment import issue as issue_owner

    key = add_token(registry.root, "reviewer", tracked_operator=True)
    add_token(registry.root, "person")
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

            manager_launch(page)
            page.goto(url)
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
            other.close()
            page.reload()
            api.expect(page.get_by_role("button", name="Sign out")).to_be_visible()
            api.expect(page.get_by_role("button", name="Administration")).to_be_hidden()

            fresh = context.new_page()
            fresh.goto(url)
            api.expect(
                fresh.get_by_text(
                    "Both browser sessions are available. Choose which identity to use.",
                    exact=True,
                )
            ).to_be_visible()
            api.expect(
                fresh.get_by_role("button", name="Global catalog")
            ).to_be_hidden()
            fresh.get_by_role("button", name="Continue Manager session").click()
            api.expect(
                fresh.get_by_role("button", name="Administration")
            ).to_be_visible()
            fresh.close()

            # Explicit owner logout must not silently restore the other actor.
            page.get_by_role("button", name="Sign out").click()
            page.reload()
            api.expect(login).to_be_visible()
            api.expect(page.get_by_role("button", name="Global catalog")).to_be_hidden()
            page.get_by_role("button", name="Continue Manager session").click()
            api.expect(
                page.get_by_role("button", name="Administration")
            ).to_be_visible()
        finally:
            browser.close()
