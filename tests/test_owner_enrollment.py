import errno, json, os, pty, queue, re, select, subprocess, sys, tempfile, threading, time
from pathlib import Path
import pytest

source = Path(__file__).resolve().parents[1]
env = {**os.environ, "PYTHONPATH": str(source / "src")}
env.pop("SOULSTEADS_SKILLSTORE_DASHBOARD_MANAGER_ORIGIN", None)
env.pop("SOULSTEADS_SKILLSTORE_DASHBOARD_LAUNCH_SOCKET", None)
env.pop("SKILLSTORE_STORE", None)
password = "Synthetic Skillstore owner password"


def cli(args):
    return subprocess.run(
        [sys.executable, "-m", "skillstore", *args],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )


def issue(args):
    master, slave = pty.openpty()
    try:
        p = subprocess.Popen(
            [sys.executable, "-m", "skillstore", *args],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=slave,
            stderr=slave,
        )
    finally:
        os.close(slave)
    try:
        data = bytearray()
        deadline = time.monotonic() + 15
        while select.select([master], [], [], max(0, deadline - time.monotonic()))[0]:
            try:
                part = os.read(master, 4096)
            except OSError as exc:
                if exc.errno == errno.EIO:
                    break
                raise
            if not part:
                break
            data.extend(part)
        assert p.wait(timeout=5) == 0, "Issuance failed (private output not logged)"
        match = re.search(
            rb"One-time enrollment code \(valid for 30 minutes\): ([A-Za-z0-9_-]{43})",
            data,
        )
        assert match
        return match.group(1).decode()
    finally:
        os.close(master)
        if p.poll() is None:
            p.kill()
            p.wait()


def start(args):
    p = subprocess.Popen(
        [sys.executable, "-m", "skillstore", *args],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    q = queue.Queue()

    def logs():
        for l in p.stderr:
            if " on http://127.0.0.1:" in l:
                q.put(l.rsplit(" on ", 1)[-1].strip())

    threading.Thread(target=logs, daemon=True).start()
    try:
        return p, q.get(timeout=15)
    except BaseException:
        p.terminate()
        p.wait()
        raise


def stop(p):
    if p.poll() is None:
        p.terminate()
        p.wait(timeout=15)


def test_real_owner_browser_enrollment():
    browser_api = pytest.importorskip("playwright.sync_api")
    sync_playwright, expect = browser_api.sync_playwright, browser_api.expect
    with tempfile.TemporaryDirectory(prefix="skillstore-owner-", dir=source) as t:
        root = Path(t)
        owner = root / "private-owner"
        owner.mkdir(mode=0o700)
        registry = root / "registry"
        token = root / "human-token"
        cli(["init", str(registry), "--reviewer", "operator"])
        args = ["--store", str(registry)]
        cli(args + ["token", "operator", "--token-file", str(token)])
        issuance = args + [
            "issue-owner-enrollment",
            "--browser-owner-dir",
            str(owner),
            "--human-actor",
            "operator",
        ]
        stale = issue(issuance)
        fresh = issue(issuance)
        serve = args + [
            "serve",
            "--private-read",
            "--host",
            "127.0.0.1",
            "--port",
            "0",
            "--browser-owner-dir",
            str(owner),
        ]
        process, origin = start(serve)
        try:
            with sync_playwright() as p:
                with p.chromium.launch(
                    executable_path=os.getenv("SKILLSTORE_TEST_CHROMIUM"),
                    chromium_sandbox=True,
                ) as browser:
                    with browser.new_context(
                        viewport={"width": 411, "height": 814}
                    ) as context:
                        page = context.new_page()
                        page.goto(origin)
                        expect(
                            page.get_by_role(
                                "heading", name="Create the first owner account"
                            )
                        ).to_be_visible()
                        form = page.locator("#owner-enrollment")
                        for code in (stale, fresh):
                            form.get_by_label("One-time enrollment code").fill(code)
                            form.get_by_label("Username").fill("operator")
                            form.get_by_label("Password").fill(password)
                            form.get_by_role("button", name="Create account").click()
                            if code == stale:
                                expect(
                                    page.get_by_text(
                                        "Could not create account", exact=False
                                    )
                                ).to_be_visible()
                        login = page.locator("#owner-login")
                        expect(login).to_be_visible()
                        expect(form).to_be_hidden()
                        assert (
                            page.evaluate(
                                "([code,password]) => fetch('/login/owner/enroll',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({code,username:'operator',password})}).then(r=>r.status)",
                                [fresh, password],
                            )
                            == 401
                        )
                        login.get_by_label("Username").fill("operator")
                        login.get_by_label("Password").fill(password)
                        login.get_by_role("button", name="Sign in").click()
                        expect(
                            page.get_by_role("button", name="Global catalog")
                        ).to_be_visible()
                        assert (
                            page.evaluate(
                                "() => fetch('/v1/rpc',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({method:'info',params:{}})}).then(r=>r.status)"
                            )
                            == 403
                        )
                        page.get_by_role("button", name="Sign out").click()
                        expect(login).to_be_visible()
                        login.get_by_label("Username").fill("operator")
                        login.get_by_label("Password").fill(password)
                        login.get_by_role("button", name="Sign in").click()
                        expect(
                            page.get_by_role("button", name="Global catalog")
                        ).to_be_visible()
                        page.get_by_role("button", name="Sign out").click()
                        expect(login).to_be_visible()
                        # Existing manual token remains independent.
                        page.get_by_text(
                            "Use an access token instead", exact=True
                        ).click()
                        page.get_by_label("Skillstore access token").fill(
                            token.read_text().strip()
                        )
                        page.get_by_role("button", name="Connect", exact=True).click()
                        expect(
                            page.get_by_role("button", name="Global catalog")
                        ).to_be_visible()
                        page.get_by_role(
                            "button", name="Disconnect", exact=True
                        ).click()
                    stop(process)
                    process, origin = start(serve)
                    with browser.new_context() as context:
                        page = context.new_page()
                        page.goto(origin)
                        login = page.locator("#owner-login")
                        expect(login).to_be_visible()
                        login.get_by_label("Username").fill("operator")
                        login.get_by_label("Password").fill(password)
                        login.get_by_role("button", name="Sign in").click()
                        expect(
                            page.get_by_role("button", name="Global catalog")
                        ).to_be_visible()
                        # UI-only dual-mode control uses the real owner cookie and
                        # a synthetic Manager advertisement; the actual
                        # Manager/Unix-socket coexistence journey is tested separately.
                        manager_rpc = []
                        hide_owner_capability = [False]

                        def dashboard_with_manager(route):
                            response = route.fetch()
                            route.fulfill(
                                response=response,
                                body=response.text().replace(
                                    "<body data-owner-account>",
                                    "<body data-manager-session>"
                                    if hide_owner_capability[0]
                                    else "<body data-owner-account data-manager-session>",
                                ),
                            )

                        def reject_unselected_manager_rpc(route):
                            manager_rpc.append(route.request.url)
                            route.fulfill(status=401, json={"ok": False})

                        # A new navigation must choose the owner even when Manager
                        # is not advertised and the browser has an owner cookie.
                        fresh = context.new_page()
                        fresh.goto(origin)
                        expect(fresh.locator("#owner-login")).to_be_visible()
                        expect(fresh.get_by_role("button", name="Global catalog")).to_be_hidden()
                        fresh.get_by_role("button", name="Continue owner session").click()
                        expect(fresh.get_by_role("button", name="Sign out")).to_be_visible()
                        fresh.close()
                        page.evaluate("history.replaceState(null, '')")
                        page.route(origin + "/", dashboard_with_manager)
                        page.route(
                            origin + "/login/manager/session/connect", reject_unselected_manager_rpc
                        )
                        page.route(
                            origin + "/login/manager/session/rpc",
                            reject_unselected_manager_rpc,
                        )
                        page.reload()
                        expect(
                            page.get_by_text(
                                "Continue as the owner, or reopen Skillstore from Manager.",
                                exact=True,
                            )
                        ).to_be_visible()
                        expect(
                            page.get_by_role("button", name="Global catalog")
                        ).to_be_hidden()
                        page.get_by_role(
                            "button", name="Continue owner session"
                        ).click()
                        expect(
                            page.get_by_role("button", name="Sign out")
                        ).to_be_visible()
                        page.reload()
                        expect(
                            page.get_by_role("button", name="Sign out")
                        ).to_be_visible()
                        hide_owner_capability[0] = True
                        page.reload()
                        expect(
                            page.get_by_role("button", name="Global catalog")
                        ).to_be_hidden()
                        expect(
                            page.get_by_role("heading", name="Connect to your registry")
                        ).to_be_visible()
                        hide_owner_capability[0] = False
                        page.reload()
                        expect(
                            page.get_by_role("button", name="Sign out")
                        ).to_be_visible()
                        with page.expect_response(origin + '/login/owner/session/logout') as logout:
                            page.get_by_role("button", name="Sign out").click()
                        assert logout.value.status == 204
                        expect(login).to_be_visible()
                        reconnects = []
                        page.on('request', lambda req: reconnects.append(req.url)
                                if req.url.endswith('/session/connect') else None)
                        page.reload()
                        expect(login).to_be_visible()
                        hide_owner_capability[0] = True
                        page.reload()
                        expect(
                            page.get_by_role("button", name="Global catalog")
                        ).to_be_hidden()
                        expect(
                            page.get_by_role("heading", name="Connect to your registry")
                        ).to_be_visible()
                        assert not manager_rpc
                        assert not reconnects
        finally:
            stop(process)
    print(
        "Actual Skillstore CLI + sandbox Chromium: enrollment, old code denial, owner sign-in/out/re-login/restart and legacy human token passed"
    )


if __name__ == "__main__":
    test_real_owner_browser_enrollment()


def test_pending_owner_is_only_bound_to_existing_human_grant(tmp_path):
    import http.client
    from skillstore.owner_enrollment import OwnerBrowser, issue, _read
    from skillstore.server import add_token, make_server, revoke_tokens
    from skillstore.store import LocalStore
    from skillstore.errors import UsageError

    registry = LocalStore.init(tmp_path / "registry", ["reviewer"])
    private = tmp_path / "owner"
    private.mkdir(mode=0o700)
    add_token(registry.root, "agent", kind="agent")
    with pytest.raises(UsageError):
        issue(registry, str(private), "agent")
    # A non-reviewing human keeps their original scope.
    add_token(registry.root, "person")
    prior = issue(registry, str(private), "person")
    code = issue(registry, str(private), "person")
    assert prior != code and code not in (private / "owner.json").read_text()
    assert (private / "owner.json").stat().st_mode & 0o777 == 0o600
    old = _read(private / "owner.json")
    assert old["access"]["review"] is False
    with make_server(
        str(registry.root), require_token_for_read=True, quiet=True
    ) as server:
        authority = f"127.0.0.1:{server.server_port}"
        origin = "http://" + authority
        server.owner_browser = OwnerBrowser(registry, str(private), authority)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()

        def post(path, body, headers=None, expected_origin=origin):
            conn = http.client.HTTPConnection(
                "127.0.0.1", server.server_port, timeout=8
            )
            try:
                conn.request(
                    "POST",
                    path,
                    json.dumps(body),
                    {
                        "Content-Type": "application/json",
                        "Origin": expected_origin,
                        **(headers or {}),
                    },
                )
                response = conn.getresponse()
                raw = response.read()
                return (
                    response.status,
                    response.getheader("Set-Cookie"),
                    json.loads(raw) if raw else None,
                )
            finally:
                conn.close()

        try:
            fields = {
                "code": code,
                "username": "person",
                "password": "Synthetic scoped owner password",
            }
            assert (
                post(
                    "/login/owner/enroll",
                    fields,
                    expected_origin="http://other.invalid",
                )[0]
                == 403
            )
            assert post("/login/owner/enroll", {**fields, "code": prior})[0] == 401
            status, cookie, result = post("/login/owner/enroll", fields)
            assert status == 201 and cookie is None and result == {"created": True}
            assert post("/login/owner/enroll", fields)[0] == 401
            with pytest.raises(UsageError):
                issue(registry, str(private), "person")
            login = {"username": fields["username"], "password": fields["password"]}
            status, cookie, result = post("/login/owner/login", login)
            assert (
                status == 200
                and "Path=/login/owner/; Max-Age=" in cookie
                and "Secure; HttpOnly; SameSite=Strict" in cookie
            )
            headers = {
                "Cookie": cookie.split(";", 1)[0],
                "X-Skillstore-Session": result["session"],
            }
            status, _, result = post(
                "/login/owner/session/rpc",
                {"method": "tracked_access", "params": {}},
                headers,
            )
            assert (
                status == 200
                and result["result"]["review"] is False
                and result["result"]["operate"] is False
            )
            assert post("/v1/rpc", {"method": "info", "params": {}}, headers)[0] == 403
            # A permission change observed by a browser request kills the old
            # session; restoring the original scope requires new sign-in.
            from skillstore.store import make_actor

            registry.set_reviewers(make_actor("operator"), add=["person"])
            assert (
                post(
                    "/login/owner/session/rpc",
                    {"method": "info", "params": {}},
                    headers,
                )[0]
                == 401
            )
            registry.set_reviewers(make_actor("operator"), remove=["person"])
            assert (
                post(
                    "/login/owner/session/rpc",
                    {"method": "info", "params": {}},
                    headers,
                )[0]
                == 401
            )
            status, cookie, result = post("/login/owner/login", login)
            assert status == 200
            headers = {
                "Cookie": cookie.split(";", 1)[0],
                "X-Skillstore-Session": result["session"],
            }
            revoke_tokens(registry.root, "person")
            assert (
                post(
                    "/login/owner/session/rpc",
                    {"method": "info", "params": {}},
                    headers,
                )[0]
                == 401
            )
            assert post("/login/owner/login", login)[0] == 401
        finally:
            server.shutdown()
            thread.join()


def test_expiry_ambiguity_and_concurrent_redemption(tmp_path):
    from skillstore.owner_enrollment import OwnerBrowser, issue, _read, _write, ENROLL
    from skillstore.manager_launch import BrowserRejection
    from skillstore.server import add_token
    from skillstore.store import LocalStore
    from skillstore.errors import UsageError
    from types import SimpleNamespace
    from concurrent.futures import ThreadPoolExecutor

    registry = LocalStore.init(tmp_path / "registry", ["reviewer"])
    private = tmp_path / "owner"
    private.mkdir(mode=0o700)
    add_token(registry.root, "ambiguous")
    add_token(registry.root, "ambiguous")
    with pytest.raises(UsageError):
        issue(registry, str(private), "ambiguous")
    add_token(registry.root, "person")
    old = issue(registry, str(private), "person")
    path = private / "owner.json"
    pending = _read(path)
    expired_at = int(time.time()) - 1
    expired = {**pending, "issued": expired_at - 1800, "expires": expired_at}
    _write(path, pending, expired)
    owner = OwnerBrowser(registry, str(private), "127.0.0.1:8765")
    request = SimpleNamespace(headers={})
    fields = {
        "code": old,
        "username": "person",
        "password": "Synthetic scoped owner password",
    }
    with pytest.raises(BrowserRejection):
        owner.authenticate(ENROLL, json.dumps(fields).encode(), request)
    code = issue(registry, str(private), "person")

    def attempt(username):
        try:
            return owner.authenticate(
                ENROLL,
                json.dumps({**fields, "code": code, "username": username}).encode(),
                request,
            )[0]
        except BrowserRejection as exc:
            return exc.status

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, ["one", "two"]))
    assert sorted(results) == [201, 401]
    assert _read(path)["username"] in ("one", "two")
