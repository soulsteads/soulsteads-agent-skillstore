import errno, json, os, pty, queue, re, select, subprocess, sys, tempfile, threading, time
import http.client
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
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
    with tempfile.TemporaryDirectory(prefix="skillstore-owner-") as t:
        root = Path(t).resolve()
        owner = root / "private-owner"
        owner.mkdir(mode=0o700)
        registry = root / "registry"
        token = root / "human-token"
        cli(["init", str(registry), "--reviewer", "operator"])
        args = ["--store", str(registry)]
        cli(args + ["token", "operator", "--tracked-operator", "--token-file", str(token)])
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
                            form.get_by_label("Username").fill("legacy-alias")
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
                                "([code,password]) => fetch('/login/owner/enroll',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({code,username:'legacy-alias',password})}).then(r=>r.status)",
                                [fresh, password],
                            )
                            == 401
                        )
                        login.get_by_label("Username").fill("legacy-alias")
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
                        login.get_by_label("Username").fill("legacy-alias")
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
                        expect(page.locator("#browser-operator")).to_be_hidden()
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
                        login.get_by_label("Username").fill("legacy-alias")
                        login.get_by_label("Password").fill(password)
                        login.get_by_role("button", name="Sign in").click()
                        expect(
                            page.get_by_role("button", name="Global catalog")
                        ).to_be_visible()
                        # UI-only dual-mode control uses the real owner cookie and
                        # a synthetic Manager advertisement; the actual
                        # Manager/Unix-socket coexistence journey is tested separately.
                        manager_rpc = []
                        expect(page.get_by_role("button", name="Agent skills")).to_be_visible()
                        expect(page.locator("#browser-operator")).to_be_hidden()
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
    import base64
    from skillstore import package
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
            assert "browser_operator" not in result["result"]
            archive = package.pack({"SKILL.md": (
                b"---\nname: private-demo\ndescription: Private fixture.\n---\n", False,
            )})
            assert post("/login/owner/session/rpc", {"method": "tracked_save", "params": {
                "owner": "qa-agent", "package_b64": base64.b64encode(archive).decode(), "expected_revision": 0,
            }}, headers)[0] == 403
            assert not (registry.root / "agent-library").exists()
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


@pytest.mark.parametrize("actor,grants", [
    ("qa-operator", {"tracked_operator": False}),
    ("outside-review", {"tracked_operator": True}),
    ("Wrong.Case", {"tracked_operator": True}),
])
def test_operator_issue_requires_both_grants_and_a_valid_exact_username(tmp_path, actor, grants):
    from skillstore.errors import UsageError
    from skillstore.owner_enrollment import issue as issue_local
    from skillstore.server import add_token
    from skillstore.store import LocalStore

    store = LocalStore.init(tmp_path / "registry", ["qa-operator", "Wrong.Case"])
    directory = tmp_path / "owner"
    directory.mkdir(mode=0o700)
    add_token(store.root, actor, **grants)
    before = {p: p.read_bytes() for p in store.root.rglob("*") if p.is_file()}
    with pytest.raises(UsageError, match="Operator enrollment requires"):
        issue_local(store, str(directory), actor, operator=True)
    assert not list(directory.iterdir())
    assert {p: p.read_bytes() for p in store.root.rglob("*") if p.is_file()} == before


def test_operator_issue_cannot_convert_an_existing_pending_enrollment(tmp_path):
    from skillstore.errors import UsageError
    from skillstore.owner_enrollment import issue as issue_local
    from skillstore.server import add_token
    from skillstore.store import LocalStore

    store = LocalStore.init(tmp_path / "registry", ["qa-operator"])
    add_token(store.root, "qa-operator", tracked_operator=True)
    directory = tmp_path / "owner"
    directory.mkdir(mode=0o700)
    issue_local(store, str(directory), "qa-operator")
    record = directory / "owner.json"
    original = record.read_bytes()
    assert "operator" not in json.loads(original)
    with pytest.raises(UsageError, match="another grant or capability"):
        issue_local(store, str(directory), "qa-operator", operator=True)
    assert record.read_bytes() == original


def test_named_operator_browser_can_save_and_independently_review(tmp_path):
    import base64
    from skillstore import package as pkg
    from skillstore.errors import NotFound, PermissionDenied
    from skillstore.remote import RemoteStore
    from skillstore.server import add_token, revoke_tokens
    from skillstore.store import LocalStore, make_actor

    browser_api = pytest.importorskip("playwright.sync_api")
    expect = browser_api.expect
    actor = "qa-operator"
    agent = "qa-agent"
    database = LocalStore.init(tmp_path / "registry", [actor])
    bearer = add_token(database.root, actor, tracked_operator=True)
    agent_bearer = add_token(database.root, agent, kind="agent")
    scoped_bearer = add_token(database.root, "qa-reader")
    owner = tmp_path / "owner"
    owner.mkdir(mode=0o700)
    args = ["--store", str(database.root)]
    code = issue(args + ["issue-owner-enrollment", "--browser-owner-dir", str(owner),
                         "--human-actor", actor, "--operator"])
    before_record = owner / "owner.json"
    pending = before_record.read_bytes()

    def bundle(body):
        return pkg.pack({"SKILL.md": (
            f"---\nname: private-demo\ndescription: Private fixture.\n---\n\n{body}\n".encode(), False
        )})

    def encoded(archive):
        return base64.b64encode(archive).decode()

    def is_rpc(method):
        return lambda response: (response.url.endswith("/login/owner/session/rpc")
                                 and response.request.post_data_json["method"] == method)

    serve = args + ["serve", "--private-read", "--host", "127.0.0.1", "--port", "0",
                    "--browser-owner-dir", str(owner)]
    process, origin = start(serve)
    try:
        agent_remote = RemoteStore(origin, agent_bearer)
        agent_remote._call("tracked_save", expected_revision=0, package_b64=encoded(bundle("Agent revision")))
        independent = agent_remote._call("tracked_submit", name="private-demo", revision=1, version="1.0.0")
        update = bundle("Operator revision")
        with browser_api.sync_playwright() as play, play.chromium.launch(
            executable_path=os.getenv("SKILLSTORE_TEST_CHROMIUM"), chromium_sandbox=True
        ) as browser, browser.new_context() as context:
            page = context.new_page()
            page.set_default_timeout(10_000)
            page.goto(origin)
            enrollment = page.locator("#owner-enrollment")
            for username in ("other-name", actor):
                enrollment.get_by_label("Username").fill(username)
                enrollment.get_by_label("Password").fill(password)
                enrollment.get_by_label("One-time enrollment code").fill(code)
                with page.expect_response(lambda response: response.url.endswith("/login/owner/enroll")) as result:
                    enrollment.get_by_role("button", name="Create account").click()
                if username != actor:
                    assert result.value.status == 401
                    assert before_record.read_bytes() == pending
                else:
                    assert result.value.status == 201
            login = page.locator("#owner-login")
            expect(login).to_be_visible()
            persisted = before_record.read_bytes()
            assert not any(secret.encode() in persisted for secret in (code, password, bearer))
            badge = page.locator("#browser-operator")
            expect(badge).to_be_hidden()

            def sign_in():
                login.get_by_label("Username").fill(actor)
                login.get_by_label("Password").fill(password)
                with page.expect_response(is_rpc("tracked_access")) as result:
                    login.get_by_role("button", name="Sign in").click()
                assert result.value.json()["result"]["browser_operator"] == actor
                expect(badge).to_have_text(f"Operator · {actor}")
                expect(badge).to_be_visible()

            sign_in()
            page.reload()
            expect(badge).to_be_visible()

            page.get_by_role("button", name="Agent skills", exact=True).click()
            page.get_by_label("Agent ID").fill(agent)
            page.get_by_role("button", name="Open agent library").click()
            card = page.locator("article").filter(has=page.get_by_role("heading", name="private-demo", exact=True))
            expect(card.get_by_text("Revision 1", exact=True)).to_be_visible()
            card.get_by_role("button", name="Use current revision for update").click()
            page.get_by_label("Skill package (.tar.gz)").set_input_files({
                "name": "private-demo.tar.gz", "mimeType": "application/gzip", "buffer": update,
            })
            with page.expect_response(is_rpc("tracked_save")) as saved:
                page.get_by_role("button", name="Save private revision", exact=True).click()
            assert saved.value.status == 200
            assert saved.value.request.post_data_json["params"]["owner"] == agent
            expect(page.locator("#status")).to_have_text("Saved private-demo, revision 2.")
            expect(card.get_by_text("Revision 2", exact=True)).to_be_visible()
            card.get_by_role("button", name="Show revisions").click()
            expect(card.get_by_text(f"Saved by {actor}", exact=False)).to_be_visible()

            fresh = RemoteStore(origin, agent_bearer)
            history = fresh._call("tracked_history", name="private-demo")
            assert [(row["owner"], row["revision"], row["saved_by"]) for row in history] == [
                (agent, 2, actor), (agent, 1, agent),
            ]
            readback = fresh._call("tracked_package", name="private-demo", revision=2)
            assert pkg.unpack(base64.b64decode(readback["package_b64"])) == pkg.unpack(update)

            # A different submitter does not let the Operator approve their own work.
            self_written = fresh._call("tracked_submit", name="private-demo", revision=2, version="1.1.0")
            page.get_by_role("button", name="Administration", exact=True).click()
            audit = database.audit()

            def decide(version, note):
                queue_card = page.locator("article").filter(
                    has=page.get_by_role("heading", name=f"private-demo {version}", exact=True))
                queue_card.get_by_role("button", name="Open agent review").click()
                view = page.locator("#detail-content")
                expect(view.get_by_role("heading", name="Package manifest")).to_be_visible()
                view.locator("summary", has_text="Approve and publish globally").click()
                form = view.locator("details[open]")
                form.get_by_label("Review note").fill(note)
                form.get_by_label("Confirm this registry change").check()
                with page.expect_response(is_rpc("tracked_decide")) as decision:
                    form.get_by_role("button", name="Approve and publish globally").click()
                return decision.value

            assert decide("1.1.0", "Review the revision I saved").status == 403
            expect(page.locator("#detail-status")).to_have_text("Access denied. Check your token and role.")
            assert database.audit() == audit
            with pytest.raises(NotFound):
                database.release("private-demo", "1.1.0")
            legacy = RemoteStore(origin, bearer)
            assert legacy._call("tracked_review_context", id=self_written["id"])["submission"]["status"] == "pending"
            page.locator("#close").click()

            assert decide("1.0.0", "Reviewed independent agent revision").status == 200
            expect(page.locator("#status")).to_have_text("Review decision recorded.")
            release = RemoteStore(origin, scoped_bearer).release("private-demo", "1.0.0")
            assert release["digest"] == independent["digest"] and release["review"]["reviewer"] == actor
            event = database.audit(subject="private-demo@1.0.0")
            assert [(e["action"], e["actor"], e["actor_kind"], e["authenticated"]) for e in event] == [
                ("version.approved", actor, "human", True),
            ]
            assert legacy._call("tracked_access") == {"own": False, "review": True, "operate": True}

            # Stale/revoked cookies and an ordinary bearer cannot append a revision.
            denied_update = bundle("Denied")
            candidate = {"owner": agent, "expected_revision": 2, "package_b64": encoded(denied_update)}
            with pytest.raises(PermissionDenied):
                RemoteStore(origin, scoped_bearer)._call("tracked_save", **candidate)

            def deny_active_save(invalidate):
                page.get_by_role("button", name="Agent skills", exact=True).click()
                page.get_by_label("Agent ID").fill(agent)
                page.get_by_role("button", name="Open agent library").click()
                expect(card.get_by_text("Revision 2", exact=True)).to_be_visible()
                card.get_by_role("button", name="Use current revision for update").click()
                page.get_by_label("Skill package (.tar.gz)").set_input_files({
                    "name": "private-demo.tar.gz", "mimeType": "application/gzip", "buffer": denied_update,
                })
                invalidate()
                with page.expect_response(is_rpc("tracked_save")) as refused:
                    page.get_by_role("button", name="Save private revision", exact=True).click()
                assert refused.value.status == 401
                expect(badge).to_be_hidden()
                expect(login).to_be_visible()

            deny_active_save(lambda: database.set_reviewers(make_actor("qa-local-admin"), remove=[actor]))
            database.set_reviewers(make_actor("qa-local-admin"), add=[actor])
            page.reload()
            expect(login).to_be_visible()
            expect(badge).to_be_hidden()
            stop(process)
            process, origin = start(serve)
            page.goto(origin)
            sign_in()
            assert before_record.read_bytes() == persisted
            deny_active_save(lambda: revoke_tokens(database.root, actor))
            login.get_by_label("Username").fill(actor)
            login.get_by_label("Password").fill(password)
            with page.expect_response(lambda response: response.url.endswith("/login/owner/login")) as refused:
                login.get_by_role("button", name="Sign in").click()
            assert refused.value.status == 401
            assert RemoteStore(origin, agent_bearer)._call("tracked_history", name="private-demo") == history
    finally:
        stop(process)


REVIEWERS_PATH = "/login/owner/session/reviewers"
REVIEWERS_ACTOR = "qa-operator"
LEGACY_REVIEWER = "Legacy reviewer"


@contextmanager
def reviewer_dashboard(tmp_path, *, operator=True, policy=None):
    from skillstore.owner_enrollment import OwnerBrowser, issue as issue_owner
    from skillstore.server import add_token, make_server
    from skillstore.store import LocalStore, write_json

    store = LocalStore.init(tmp_path / "registry", [REVIEWERS_ACTOR, LEGACY_REVIEWER])
    if policy:
        with store._lock():
            config = store.config()
            config["policy"].update(policy)
            write_json(store.root / "store.json", config)
    key = add_token(store.root, REVIEWERS_ACTOR, tracked_operator=True)
    owner = tmp_path / "private-owner"
    owner.mkdir(mode=0o700)
    code = issue_owner(store, str(owner), REVIEWERS_ACTOR, operator=operator)
    with make_server(str(store.root), require_token_for_read=True, quiet=True) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        server.owner_browser = OwnerBrowser(server.RequestHandlerClass.store, str(owner), origin[7:])
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        worker.start()

        def post(path, body, headers=None):
            with_response = http.client.HTTPConnection(origin[7:], timeout=5)
            try:
                with_response.request("POST", path, body if isinstance(body, bytes) else json.dumps(body),
                                      {"Origin": origin, "Content-Type": "application/json", **(headers or {})})
                response = with_response.getresponse()
                raw = response.read()
                return response.status, response.headers, json.loads(raw) if raw else None
            finally:
                with_response.close()

        fields = {"username": REVIEWERS_ACTOR, "password": password}

        def sign_in(headers=None):
            status, response, result = post("/login/owner/login", fields, headers)
            assert status == 200
            return {"Cookie": response["Set-Cookie"].split(";")[0],
                    "X-Skillstore-Session": result["session"]}

        try:
            assert post("/login/owner/enroll", {**fields, "code": code})[0] == 201
            yield store, key, server.owner_browser, origin, post, sign_in
        finally:
            server.shutdown()
            worker.join(timeout=5)
            assert not worker.is_alive()


def reviewer_files(store):
    return tuple((store.root / name).read_bytes() for name in ("store.json", "audit.jsonl", "access/tokens.json"))


def test_named_operator_reviewer_settings_through_loopback(tmp_path):
    from skillstore.store import LocalStore

    with reviewer_dashboard(tmp_path, policy={"allow_self_review": True, "allow_agent_review": True}) as (
        store, key, _, _, post, sign_in
    ):
        headers = sign_in()
        before = reviewer_files(store)
        initial = store.config()
        status, response, view = post(REVIEWERS_PATH, {}, headers)
        assert status == 200
        assert response["Cache-Control"] == "no-store" and "Set-Cookie" not in response
        assert set(view) == {"reviewers", "expected"}
        assert view["reviewers"] == [LEGACY_REVIEWER, REVIEWERS_ACTOR]
        assert re.fullmatch(r"[a-f0-9]{64}", view["expected"])
        assert not any(secret in json.dumps(view) for secret in (key, password, *headers.values()))
        assert reviewer_files(store) == before

        add = {"action": "add", "reviewer": "new.reviewer:qa", "expected": view["expected"]}
        remove = {"action": "remove", "index": 0, "expected": view["expected"]}
        duplicate = ('{"action":"add",' + json.dumps(remove)[1:]).encode()
        for body, expected in [(None, 400), ([], 400), (duplicate, 400),
                               ({**add, "allow_self_review": True}, 400), ({**add, "reviewer": []}, 400),
                               ({**add, "reviewer": " bad\nname "}, 400), ({**add, "reviewer": "a" * 129}, 400),
                               ({**add, "expected": "invalid"}, 400), ({**add, "reviewer": REVIEWERS_ACTOR}, 409),
                               ({**remove, "index": False}, 400), ({**remove, "index": 4}, 400),
                               ({**remove, "index": 1}, 403), (b" " * 4096, 413)]:
            assert post(REVIEWERS_PATH, body, headers)[0] == expected
            assert reviewer_files(store) == before
        for wrong, expected in [({}, 401), ({"Cookie": headers["Cookie"]}, 401),
                                ({"X-Skillstore-Session": headers["X-Skillstore-Session"]}, 401),
                                ({"Authorization": "Bearer " + key}, 403),
                                ({**headers, "Origin": "http://else.invalid"}, 403),
                                ({**headers, "Host": "localhost"}, 403)]:
            assert post(REVIEWERS_PATH, add, wrong)[0] == expected
            assert reviewer_files(store) == before
        assert post(REVIEWERS_PATH, add, {**headers, "Authorization": "Bearer " + key})[0] == 403
        assert reviewer_files(store) == before
        for route, auth, expected in [("/v1/rpc", {"Authorization": "Bearer " + key}, 400),
                                      ("/login/owner/session/rpc", headers, 403)]:
            assert post(route, {"method": "set_reviewers", "params": {"add": [add["reviewer"]]}}, auth)[0] == expected
            assert reviewer_files(store) == before

        replacement = sign_in(headers)
        for stale in (headers, {**replacement, "X-Skillstore-Session": headers["X-Skillstore-Session"]}):
            assert post(REVIEWERS_PATH, add, stale)[0] == 401
            assert reviewer_files(store) == before
        status, _, updated = post(REVIEWERS_PATH, add, replacement)
        assert status == 200
        assert updated["reviewers"] == [LEGACY_REVIEWER, add["reviewer"], REVIEWERS_ACTOR]
        assert updated["expected"] != view["expected"]
        changed = reviewer_files(store)
        assert post(REVIEWERS_PATH, remove, replacement)[0] == 409
        assert reviewer_files(store) == changed
        status, _, final = post(REVIEWERS_PATH, {**remove, "expected": updated["expected"]}, replacement)
        assert status == 200 and final["reviewers"] == [add["reviewer"], REVIEWERS_ACTOR]
        assert post(REVIEWERS_PATH, {}, replacement)[2] == final
        fresh = LocalStore(store.root)
        assert fresh.config() == {**initial, "policy": {**initial["policy"], "reviewers": final["reviewers"]}}
        entries = sorted(fresh.audit(subject="store"), key=lambda entry: entry["seq"])
        assert len(entries) == 3 and entries[0]["action"] == "store.init"
        assert [(e["action"], e["actor"], e["actor_kind"], e["authenticated"], e["details"]) for e in entries[1:]] == [
            ("store.reviewers", REVIEWERS_ACTOR, "human", True, {"reviewers": result["reviewers"]})
            for result in (updated, final)
        ]
        assert fresh.verify()["ok"] and reviewer_files(store)[2] == before[2]


def test_ordinary_owner_with_same_grant_cannot_read_or_edit_reviewer_settings(tmp_path):
    with reviewer_dashboard(tmp_path, operator=False) as (store, _, _, _, post, sign_in):
        headers = sign_in()
        status, _, roles = post("/login/owner/session/rpc", {"method": "tracked_access", "params": {}}, headers)
        assert status == 200 and roles["result"] == {"own": False, "review": True, "operate": True}
        before = reviewer_files(store)
        for body in ({}, {"action": "add", "reviewer": "other", "expected": "0" * 64}):
            assert post(REVIEWERS_PATH, body, headers)[0] == 403
            assert reviewer_files(store) == before


def test_reviewer_settings_recheck_after_waiting_for_registry_lock(tmp_path, monkeypatch):
    from skillstore.store import make_actor

    with reviewer_dashboard(tmp_path) as (store, _, owner, _, post, sign_in):
        headers = sign_in()
        status, _, view = post(REVIEWERS_PATH, {}, headers)
        assert status == 200
        attempted = threading.Event()
        original = owner.store._lock

        @contextmanager
        def observe_lock():
            attempted.set()
            with original():
                yield

        monkeypatch.setattr(owner.store, "_lock", observe_lock)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with store._lock():
                body = {"action": "add", "expected": view["expected"], "reviewer": "must-not-write"}
                request = pool.submit(post, REVIEWERS_PATH, body, headers)
                assert attempted.wait(2) and not request.done()
                store.set_reviewers(make_actor("fixture-local"), remove=[REVIEWERS_ACTOR])
                intervening = reviewer_files(store)
            assert request.result(timeout=5)[0] == 401
        assert reviewer_files(store) == intervening


@pytest.mark.parametrize("audit_visible", [False, True])
def test_reviewer_settings_reports_uncertain_config_first_failure(tmp_path, monkeypatch, audit_visible):
    import fcntl
    from skillstore.store import LocalStore

    with reviewer_dashboard(tmp_path) as (store, _, owner, _, post, sign_in):
        headers = sign_in()
        status, _, view = post(REVIEWERS_PATH, {}, headers)
        assert status == 200
        before = reviewer_files(store)
        observed = []

        def assert_registry_locked():
            with (store.root / ".lock").open("r+") as lock:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

        writer = owner.store.set_reviewers

        def observed_write(actor, **change):
            # The outer authority lock must still be held before the existing
            # writer acquires its own (re-entrant) lock.
            assert_registry_locked()
            return writer(actor, **change)

        def fail_audit(*args):
            assert_registry_locked()
            observed.append(reviewer_files(store))
            raise OSError("fixture-private failure details")

        with monkeypatch.context() as m:
            m.setattr(owner.store, "set_reviewers", observed_write)
            m.setattr(owner.store, "_sync_audit_directory" if audit_visible else "_audit", fail_audit)
            body = {"action": "add", "expected": view["expected"], "reviewer": "uncertain-reviewer"}
            status, _, error = post(REVIEWERS_PATH, body, headers)
        assert status == 500 and error["error"] == "reviewer_update_uncertain"
        assert "may have changed" in error["message"] and "fixture-private" not in json.dumps(error)
        fresh = LocalStore(store.root)
        expected = [*view["reviewers"], "uncertain-reviewer"]
        assert fresh.config()["policy"]["reviewers"] == expected
        after = reviewer_files(fresh)
        assert observed == [after]
        assert after[0] != before[0] and after[2] == before[2]
        assert (after[1] != before[1]) == audit_visible
        assert len([e for e in fresh.audit() if e["action"] == "store.reviewers"]) == int(audit_visible)
        assert post(REVIEWERS_PATH, {}, headers)[2]["reviewers"] == expected
        assert post(REVIEWERS_PATH, body, headers)[0] == 409
        assert reviewer_files(fresh) == after


@pytest.mark.parametrize("operator", [True, False])
def test_browser_reviewer_settings_controls(tmp_path, operator):
    from skillstore.store import LocalStore, make_actor

    api = pytest.importorskip("playwright.sync_api")
    with (reviewer_dashboard(tmp_path, operator=operator) as (store, _, _, origin, _, _),
          api.sync_playwright() as pw,
          pw.chromium.launch(executable_path=os.getenv("SKILLSTORE_TEST_CHROMIUM"), chromium_sandbox=True) as browser,
          browser.new_context(viewport={"width": 390, "height": 844}) as context):
        page = context.new_page()
        rpc_url = origin + "/login/owner/session/rpc"
        settings_requests, info_requests = [], []
        page.on("request", lambda request: settings_requests.append(request.post_data_json)
                if request.url == origin + REVIEWERS_PATH else None)
        page.on("request", lambda request: info_requests.append(request)
                if request.url == rpc_url and request.post_data_json["method"] == "info" else None)
        page.goto(origin)
        form = page.locator("#owner-login")
        form.get_by_label("Username").fill(REVIEWERS_ACTOR)
        form.get_by_label("Password").fill(password)
        form.get_by_role("button", name="Sign in").click()
        api.expect(page.get_by_role("button", name="Sign out")).to_be_visible()
        administration = page.get_by_role("button", name="Administration", exact=True)
        registry = page.get_by_role("button", name="Registry", exact=True)
        registry_info = page.locator("#view pre")
        administration.click()
        api.expect(page.get_by_role("heading", name="Reviewer administration")).to_be_visible()
        panel = page.get_by_role("region", name="Registry reviewers")
        if not operator:
            api.expect(page.get_by_role("button", name="Verify registry integrity")).to_be_visible()
            api.expect(panel).to_have_count(0)
            registry.click()
            api.expect(registry_info).to_contain_text(f'"{LEGACY_REVIEWER}"')
            assert len(info_requests) == 1  # Sign-in only for a legacy owner.
            assert not settings_requests
            assert store.config()["policy"]["reviewers"] == [LEGACY_REVIEWER, REVIEWERS_ACTOR]
            assert len(store.audit(subject="store")) == 1
            return

        api.expect(panel.get_by_text(REVIEWERS_ACTOR, exact=True)).to_be_visible()
        api.expect(panel.get_by_text(LEGACY_REVIEWER, exact=True)).to_be_visible()
        api.expect(panel.get_by_role("button", name=f"Remove {REVIEWERS_ACTOR}")).to_have_count(0)
        panel.get_by_label("Reviewer actor ID").fill("extra-reviewer")
        with page.expect_response(lambda response: response.url == origin + REVIEWERS_PATH) as added:
            panel.get_by_role("button", name="Add reviewer").click()
        assert added.value.status == 200
        api.expect(panel.get_by_text("extra-reviewer", exact=True)).to_be_visible()
        assert "extra-reviewer" in LocalStore(store.root).config()["policy"]["reviewers"]
        with page.expect_response(lambda response: response.url == origin + REVIEWERS_PATH) as removed:
            panel.get_by_role("button", name=f"Remove {LEGACY_REVIEWER}").click()
        assert removed.value.status == 200
        api.expect(panel.get_by_text(LEGACY_REVIEWER, exact=True)).to_have_count(0)
        assert [request.get("action") for request in settings_requests] == [None, "add", "remove"]
        fresh = LocalStore(store.root)
        assert fresh.config()["policy"]["reviewers"] == ["extra-reviewer", REVIEWERS_ACTOR]
        assert [(e["actor"], e["authenticated"]) for e in fresh.audit(subject="store") if e["action"] == "store.reviewers"] == [
            (REVIEWERS_ACTOR, True), (REVIEWERS_ACTOR, True),
        ]
        registry.click()
        api.expect(registry_info).to_contain_text('"extra-reviewer"')
        assert json.loads(registry_info.inner_text())["policy"]["reviewers"] == fresh.config()["policy"]["reviewers"]

        page.reload()
        administration.click()
        api.expect(panel.get_by_text("extra-reviewer", exact=True)).to_be_visible()
        api.expect(panel.get_by_text(LEGACY_REVIEWER, exact=True)).to_have_count(0)

        # A genuinely stale snapshot makes no change. Manual refresh (not an
        # automatic replay) restores controls while preserving the add draft.
        store.set_reviewers(make_actor("fixture-local"), add=["intervening-reviewer"])
        after_intervention = reviewer_files(store)
        actor = panel.get_by_label("Reviewer actor ID")
        add = panel.get_by_role("button", name="Add reviewer")
        refresh = panel.get_by_role("button", name="Refresh reviewer list")
        actor.fill("ack-lost-reviewer")
        with page.expect_response(lambda response: response.url == origin + REVIEWERS_PATH) as conflict:
            add.click()
        assert conflict.value.status == 409 and reviewer_files(store) == after_intervention
        api.expect(panel.get_by_text("Refresh the list.", exact=False)).to_be_visible()
        api.expect(add).to_be_disabled()
        refresh.click()
        api.expect(panel.get_by_text("intervening-reviewer", exact=True)).to_be_visible()
        api.expect(actor).to_have_value("ack-lost-reviewer")

        # Forward a real write, verify it persisted, then drop only its acknowledgement.
        delivered = []

        def lose_reply(route):
            response = route.fetch()
            delivered.append(response.status)
            assert "ack-lost-reviewer" in LocalStore(store.root).config()["policy"]["reviewers"]
            route.abort()

        page.route(origin + REVIEWERS_PATH, lose_reply, times=1)
        add.click()
        api.expect(panel.get_by_text("Reviewer settings may have changed.", exact=False)).to_be_visible()
        assert delivered == [200]
        api.expect(add).to_be_disabled()
        after_lost_reply = reviewer_files(store)
        page.route(origin + REVIEWERS_PATH, lambda route: route.abort(), times=1)
        refresh.click()
        api.expect(panel.get_by_text("Reviewer list unavailable.", exact=False)).to_be_visible()
        api.expect(panel.get_by_text("Reviewer settings may have changed.", exact=False)).to_be_visible()
        api.expect(add).to_be_disabled()
        refresh.click()
        api.expect(panel.get_by_text("ack-lost-reviewer", exact=True)).to_be_visible()
        uncertain = panel.get_by_text("Reviewer settings may have changed.", exact=False)
        api.expect(uncertain).to_be_visible()

        # A failed Registry read must not fall back to sign-in policy, and successful
        # readback is not retroactive confirmation of a lost write acknowledgement.
        status = page.locator("#status")

        def fail_info(route):
            assert route.request.post_data_json["method"] == "info"
            route.abort()

        page.route(rpc_url, fail_info, times=1)
        registry.click()
        api.expect(status).to_contain_text("Registry information unavailable.")
        api.expect(registry_info).to_have_count(0)
        registry.click()
        api.expect(registry_info).to_contain_text('"ack-lost-reviewer"')
        assert json.loads(registry_info.inner_text())["policy"]["reviewers"] == fresh.config()["policy"]["reviewers"]
        api.expect(status).to_be_empty()

        # Hold a genuine info response until Administration is fully rendered.
        # Observe browser JSON consumption before checking the still-current view.
        page.evaluate("""() => {
            const parse = Response.prototype.json;
            Response.prototype.json = async function () {
                const data = await parse.call(this);
                if (data.result?.policy) requestAnimationFrame(() => {
                    document.documentElement.dataset.fixtureInfoConsumed = 'true';
                });
                return data;
            };
        }""")

        def return_info_after_navigation(route):
            assert route.request.post_data_json["method"] == "info"
            response = route.fetch()
            assert response.ok
            try:
                administration.click()
                api.expect(status).to_have_text("0 matching review items.")
            finally:
                route.fulfill(response=response)

        page.route(rpc_url, return_info_after_navigation, times=1)
        registry.click()
        api.expect(page.locator("html")).to_have_attribute("data-fixture-info-consumed", "true")
        api.expect(status).to_have_text("0 matching review items.")
        api.expect(page.get_by_role("heading", name="Reviewer administration")).to_be_visible()
        api.expect(uncertain).to_be_visible()
        assert [r["reviewer"] for r in settings_requests if r.get("action") == "add"] == [
            "extra-reviewer", "ack-lost-reviewer", "ack-lost-reviewer",
        ]
        assert reviewer_files(store) == after_lost_reply
        events = [e for e in LocalStore(store.root).audit(subject="store")
                  if e["actor"] == REVIEWERS_ACTOR and "ack-lost-reviewer" in e["details"]["reviewers"]]
        assert len(events) == 1 and events[0]["authenticated"]


@pytest.mark.parametrize("leave_registry", [False, True], ids=["stay", "leave"])
def test_registry_waits_for_pending_reviewer_write(tmp_path, leave_registry):
    import asyncio

    from skillstore.store import LocalStore

    api = pytest.importorskip("playwright.async_api")
    reviewer = "pending-reviewer"

    async def exercise(store, origin):
        async with api.async_playwright() as pw:
            browser = await pw.chromium.launch(
                executable_path=os.getenv("SKILLSTORE_TEST_CHROMIUM"), chromium_sandbox=True
            )
            try:
                page = await browser.new_page()
                await page.goto(origin)
                form = page.locator("#owner-login")
                await form.get_by_label("Username").fill(REVIEWERS_ACTOR)
                await form.get_by_label("Password").fill(password)
                await form.get_by_role("button", name="Sign in").click()
                administration = page.get_by_role("button", name="Administration", exact=True)
                await administration.click()
                panel = page.get_by_role("region", name="Registry reviewers")
                await api.expect(panel.get_by_text(LEGACY_REVIEWER, exact=True)).to_be_visible()

                # Observe info dispatch in the browser's click turn, without replacing
                # the transport or relying on when Playwright sees the network event.
                await page.evaluate("""() => {
                    const fetch = window.fetch;
                    window.fixtureInfoViews = [];
                    window.fetch = function (url, options) {
                        if (url === '/login/owner/session/rpc' && JSON.parse(options.body).method === 'info') {
                            window.fixtureInfoViews.push(document.querySelector('#view h2').textContent);
                        }
                        return fetch.call(this, url, options);
                    };
                }""")
                held, release = asyncio.Event(), asyncio.Event()
                forwarded = []

                async def hold_write(route):
                    if route.request.method != "POST" or route.request.post_data_json.get("action") != "add":
                        await route.continue_()
                        return
                    held.set()
                    await release.wait()
                    response = await route.fetch(timeout=5000, max_redirects=0)
                    forwarded.append((route.request.post_data_json["reviewer"], response.status))
                    await route.fulfill(response=response)

                await page.route(origin + REVIEWERS_PATH, hold_write)
                registry_info = page.locator("#view pre")
                initial = LocalStore(store.root).config()["policy"]["reviewers"]
                try:
                    await panel.get_by_label("Reviewer actor ID").fill(reviewer)
                    await panel.get_by_role("button", name="Add reviewer").click()
                    await asyncio.wait_for(held.wait(), timeout=5)
                    await page.get_by_role("button", name="Registry", exact=True).click()
                    await api.expect(page.get_by_role("heading", name="Registry", exact=True)).to_be_visible()
                    assert LocalStore(store.root).config()["policy"]["reviewers"] == initial
                    assert await page.evaluate("window.fixtureInfoViews") == [], (
                        "Registry requested info while the reviewer POST was still held before forwarding"
                    )
                    await api.expect(registry_info).to_have_count(0)
                    if leave_registry:
                        await administration.click()
                        await api.expect(page.get_by_role("heading", name="Reviewer administration")).to_be_visible()
                finally:
                    release.set()
                    await page.unroute_all(behavior="wait")

                assert forwarded == [(reviewer, 200)]
                persisted = LocalStore(store.root).config()["policy"]["reviewers"]
                assert persisted == sorted([*initial, reviewer])
                if leave_registry:
                    await api.expect(panel.get_by_text("Registry reviewers updated.")).to_be_visible()
                    await api.expect(panel.get_by_text(reviewer, exact=True)).to_be_visible()
                    await api.expect(registry_info).to_have_count(0)
                    assert await page.evaluate("window.fixtureInfoViews") == []
                else:
                    await api.expect(registry_info).to_contain_text(f'"{reviewer}"')
                    assert json.loads(await registry_info.inner_text())["policy"]["reviewers"] == persisted
                    await api.expect(page.locator("#status")).to_be_empty()
                    assert await page.evaluate("window.fixtureInfoViews") == ["Registry"]
            finally:
                await browser.close()

    with reviewer_dashboard(tmp_path) as (store, _, _, origin, _, _):
        asyncio.run(exercise(store, origin))
