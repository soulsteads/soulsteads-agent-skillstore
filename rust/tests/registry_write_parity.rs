#![cfg(any(target_os = "linux", target_os = "macos"))]

use base64::{engine::general_purpose::STANDARD, Engine};
use serde_json::{json, Value};
use skillstore_port::{package, registry::Registry, submission};
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
    process::Stdio,
    time::Duration,
};
use tokio::io::{AsyncBufReadExt, BufReader};

struct Store {
    temp: tempfile::TempDir,
    root: PathBuf,
    token: String,
}

impl Store {
    fn new() -> Self {
        let temp = tempfile::tempdir().unwrap();
        let directory = temp.path().canonicalize().unwrap();
        let root = directory.join("registry");
        skillstore_port::init::init(&root, &["reviewer".into()], "operator", "human").unwrap();
        let key = directory.join("key");
        skillstore_port::access_tokens::mint_to_file(
            &root,
            "agent-writer",
            "agent",
            false,
            "2026-12-16T00:00:00Z",
            &key,
        )
        .unwrap();
        let token = fs::read_to_string(key).unwrap().trim().to_owned();
        Self { temp, root, token }
    }

    async fn start(&self) -> Server {
        self.start_mode(&[], None).await
    }

    async fn start_mode(&self, args: &[&str], env: Option<&str>) -> Server {
        let mut command = tokio::process::Command::new(env!("CARGO_BIN_EXE_skillstore-rust"));
        command.env_remove("SOULSTEADS_WEB_UI");
        if let Some(value) = env {
            command.env("SOULSTEADS_WEB_UI", value);
        }
        let mut child = command
            .arg("--store")
            .arg(&self.root)
            .args(["serve", "--port", "0"])
            .args(args)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .kill_on_drop(true)
            .spawn()
            .unwrap();
        let mut stderr = BufReader::new(child.stderr.take().unwrap()).lines();
        let startup = tokio::time::timeout(Duration::from_secs(10), stderr.next_line())
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        let url = startup
            .strip_prefix("Skillstore Rust listening on ")
            .unwrap_or_else(|| panic!("server did not start: {startup}"));
        assert!(url.starts_with("http://127.0.0.1:"));
        Server {
            _child: child,
            url: format!("{url}/v1/rpc"),
            client: reqwest::Client::builder()
                .no_proxy()
                .timeout(Duration::from_secs(5))
                .build()
                .unwrap(),
        }
    }

    fn seed_pending(&self) -> (Value, Vec<u8>) {
        // Produce a real durable stage + journal via the port's intended
        // prepare-only fixture API. This stops before audit and publication;
        // no journal is hand-built, moved between roots, or claimed as a crash.
        let staged =
            submission::prepare(&self.root, &archive(), "1.0.0", "original-author").unwrap();
        let journal = fs::read(self.root.join(".transaction.json")).unwrap();
        let intent: Value = serde_json::from_slice(&journal).unwrap();
        assert!(self
            .root
            .join(intent["stage"].as_str().unwrap())
            .join("release.json")
            .is_file());
        assert!(!self.root.join("skills/fixture/versions/1.0.0").exists());
        (staged, journal)
    }
}

struct Server {
    _child: tokio::process::Child,
    url: String,
    client: reqwest::Client,
}

#[tokio::test]
async fn html_document_identifies_skillstore_without_changing_rpc_authority() {
    let store = Store::new();
    let server = store.start().await;
    let origin = server.url.strip_suffix("/v1/rpc").unwrap();
    let page = server
        .client
        .get(format!("{origin}/"))
        .send()
        .await
        .unwrap();
    assert!(page.status().is_success());
    assert_eq!(
        page.headers().get("x-soulsteads-product").unwrap(),
        "skillstore"
    );
    assert_eq!(page.headers()["content-type"], "text/html; charset=utf-8");
    let asset = server
        .client
        .get(format!("{origin}/ui/app.js"))
        .send()
        .await
        .unwrap();
    assert!(asset.status().is_success());
    assert!(asset.headers().get("x-soulsteads-product").is_none());
    assert_eq!(
        asset.headers()["content-type"],
        "text/javascript; charset=utf-8"
    );
    for (path, content_type) in [
        ("/ui/app.css", "text/css; charset=utf-8"),
        ("/ui/favicon.svg", "image/svg+xml; charset=utf-8"),
    ] {
        let response = server
            .client
            .get(format!("{origin}{path}"))
            .send()
            .await
            .unwrap();
        assert_eq!(response.status(), 200);
        assert_eq!(response.headers()["content-type"], content_type);
    }
    let (status, _) = server.rpc(None, "submit", json!({})).await;
    assert_eq!(status, 403);
}

#[tokio::test]
async fn api_only_disables_browser_surfaces_without_changing_registry_authority() {
    let store = Store::new();
    for (args, env) in [
        (vec!["--private-read"], Some("false")),
        (vec!["--private-read"], Some("0")),
        (vec!["--private-read", "--no-web-ui"], Some("true")),
        (vec!["--private-read", "--no-web-ui"], Some("invalid")),
    ] {
        let server = store.start_mode(&args, env).await;
        let origin = server.url.strip_suffix("/v1/rpc").unwrap();
        for path in [
            "/",
            "/ui/app.js",
            "/ui/library.js",
            "/ui/agents.js",
            "/ui/app.css",
            "/ui/favicon.svg",
            "/ui/sync-issues.json",
        ] {
            let response = server
                .client
                .get(format!("{origin}{path}"))
                .send()
                .await
                .unwrap();
            assert_eq!(response.status(), 404, "{path}");
        }
        for action in ["session", "logout", "rpc"] {
            let response = server
                .client
                .post(format!("{origin}/v1/browser/{action}"))
                .bearer_auth(&store.token)
                .json(&json!({"method":"tracked_access"}))
                .send()
                .await
                .unwrap();
            assert_eq!(response.status(), 404, "{action}");
            assert!(response.headers().get("set-cookie").is_none());
        }
        let health = server
            .client
            .get(format!("{origin}/v1/health"))
            .send()
            .await
            .unwrap();
        assert_eq!(health.status(), 200);
        assert_eq!(server.rpc(None, "tracked_access", json!({})).await.0, 403);
        assert_eq!(
            server
                .rpc(Some("invalid-fixture-token"), "tracked_access", json!({}))
                .await
                .0,
            403
        );
        assert_eq!(
            server
                .rpc(Some(&store.token), "tracked_access", json!({}))
                .await
                .0,
            200
        );
    }
    for enabled in [Some("true"), Some("1"), None] {
        let server = store.start_mode(&["--private-read"], enabled).await;
        let origin = server.url.strip_suffix("/v1/rpc").unwrap();
        assert_eq!(
            server
                .client
                .get(format!("{origin}/"))
                .send()
                .await
                .unwrap()
                .status(),
            200
        );
    }
    let mut invalid = tokio::process::Command::new(env!("CARGO_BIN_EXE_skillstore-rust"));
    invalid
        .arg("--store")
        .arg(&store.root)
        .args(["serve", "--port", "0"])
        .env("SOULSTEADS_WEB_UI", "invalid")
        .kill_on_drop(true);
    let output = tokio::time::timeout(Duration::from_secs(5), invalid.output())
        .await
        .unwrap()
        .unwrap();
    assert!(!output.status.success());
    assert!(String::from_utf8_lossy(&output.stderr)
        .contains("SOULSTEADS_WEB_UI must be true, false, 1, or 0"));
    assert!(!String::from_utf8_lossy(&output.stderr).contains("listening"));
}

impl Server {
    async fn rpc(&self, token: Option<&str>, method: &str, params: Value) -> (u16, Value) {
        let mut request = self
            .client
            .post(&self.url)
            .json(&json!({"method": method, "params": params}));
        if let Some(token) = token {
            request = request.bearer_auth(token);
        }
        let response = request.send().await.unwrap();
        (response.status().as_u16(), response.json().await.unwrap())
    }
}

fn archive() -> Vec<u8> {
    package::pack(&package::Tree::from([("SKILL.md".into(), package::File {
        content: b"---\nname: fixture\ndescription: Registry write parity fixture\n---\nInert fixture.\n".to_vec(),
        executable: false,
    })])).unwrap()
}

fn submit_params() -> Value {
    json!({"package_b64": STANDARD.encode(archive()), "version":"2.0.0", "source":{"type":"test", "id":"next"}, "changelog":"next"})
}

fn snapshot(root: &Path) -> BTreeMap<PathBuf, Option<Vec<u8>>> {
    fn walk(root: &Path, dir: &Path, out: &mut BTreeMap<PathBuf, Option<Vec<u8>>>) {
        for entry in fs::read_dir(dir).unwrap() {
            let entry = entry.unwrap();
            let path = entry.path();
            let relative = path.strip_prefix(root).unwrap().to_owned();
            let ty = entry.file_type().unwrap();
            if ty.is_dir() {
                out.insert(relative, None);
                walk(root, &path, out);
            } else {
                assert!(ty.is_file(), "unexpected fixture entry: {path:?}");
                out.insert(relative, Some(fs::read(path).unwrap()));
            }
        }
    }
    let mut out = BTreeMap::new();
    walk(root, root, &mut out);
    out
}

fn audit(root: &Path) -> Vec<Value> {
    fs::read_to_string(root.join("audit.jsonl"))
        .unwrap()
        .lines()
        .map(|row| serde_json::from_str(row).unwrap())
        .collect()
}

fn expected_event(
    row: &Value,
    previous: &Value,
    actor: &str,
    kind: &str,
    authenticated: bool,
    action: &str,
    subject: &str,
    details: Value,
    event_id: &Value,
) {
    assert_eq!(
        *row,
        json!({
            "seq": previous["seq"].as_u64().unwrap() + 1, "prev":previous["hash"],
            "at":row["at"], "hash":row["hash"], "event_id":event_id,
            "actor":actor, "actor_kind":kind, "authenticated":authenticated,
            "action":action, "subject":subject, "details":details,
        })
    );
    assert!(row["at"].as_str().is_some_and(|at| at.ends_with('Z')));
}

#[tokio::test]
async fn authenticated_http_submit_recovers_post_startup_intent_once() {
    let store = Store::new();
    let server = store.start().await;
    let before = audit(&store.root);
    let (staged, raw) = store.seed_pending();
    let intent: Value = serde_json::from_slice(&raw).unwrap();
    assert_eq!(audit(&store.root), before);
    let (status, body) = server
        .rpc(Some(&store.token), "submit", submit_params())
        .await;
    assert_eq!(status, 200, "{body}");
    let next = &body["result"];
    assert_eq!(next["version"], "2.0.0");
    assert_eq!(
        next["provenance"]["submitted_by"],
        json!({"actor":"agent-writer","kind":"agent","authenticated":true})
    );
    let registry = Registry::open(&store.root).unwrap();
    assert_eq!(registry.release("fixture", "1.0.0").unwrap(), staged);
    assert_eq!(registry.release("fixture", "2.0.0").unwrap(), *next);
    assert!(!store.root.join(".transaction.json").exists());
    assert!(!store.root.join(intent["stage"].as_str().unwrap()).exists());
    let rows = audit(&store.root);
    assert_eq!(&rows[..before.len()], &before);
    let [recovered, submitted] = &rows[before.len()..] else {
        panic!("expected two exact audit rows: {rows:?}")
    };
    expected_event(
        recovered,
        before.last().unwrap(),
        "original-author",
        "human",
        false,
        "version.submitted",
        "fixture@1.0.0",
        json!({"digest":staged["digest"], "source":{"type":"unspecified"}}),
        &intent["event_id"],
    );
    assert_ne!(submitted["event_id"], recovered["event_id"]);
    expected_event(
        submitted,
        recovered,
        "agent-writer",
        "agent",
        true,
        "version.submitted",
        "fixture@2.0.0",
        json!({"digest":next["digest"], "source":{"type":"test", "id":"next"}}),
        &submitted["event_id"],
    );
    assert_eq!(registry.verify().unwrap()["ok"], true);
    let after = snapshot(&store.root);
    assert_eq!(
        server
            .rpc(Some(&store.token), "submit", submit_params())
            .await
            .0,
        409
    );
    assert_eq!(snapshot(&store.root), after);
}

#[tokio::test]
async fn reads_and_unauthorized_or_malformed_writes_do_not_recover() {
    let store = Store::new();
    let server = store.start().await;
    store.seed_pending();
    let before = snapshot(&store.root);
    for (token, method, params, code) in [
        (None, "submit", submit_params(), 403),
        (Some("invalid"), "submit", submit_params(), 403),
        (None, "submit", bad_archive_params(), 403),
        (Some("invalid"), "submit", bad_archive_params(), 403),
        (None, "audit", json!({}), 409),
        (Some(store.token.as_str()), "audit", json!({}), 409),
        (
            Some(store.token.as_str()),
            "submit",
            json!({"version":"2.0.0", "package_b64":"!"}),
            400,
        ),
        (
            Some(store.token.as_str()),
            "submit",
            json!({"version":"bad", "package_b64":STANDARD.encode(archive())}),
            400,
        ),
    ] {
        let (status, body) = server.rpc(token, method, params).await;
        assert_eq!(status, code, "{method}: {body}");
        assert_eq!(snapshot(&store.root), before, "{method} changed registry");
    }
}

#[tokio::test]
async fn authenticated_submit_does_not_touch_unknown_intent() {
    let store = Store::new();
    let server = store.start().await;
    // Deliberately unsupported input, not a fabricated interruption fixture.
    fs::write(
        store.root.join(".transaction.json"),
        b"{\"kind\":\"future-intent\"}\n",
    )
    .unwrap();
    let before = snapshot(&store.root);
    for params in [submit_params(), bad_archive_params()] {
        let (status, body) = server.rpc(Some(&store.token), "submit", params).await;
        assert_eq!(status, 409, "{body}");
        assert_eq!(body["error"], "conflict");
        assert_eq!(snapshot(&store.root), before);
    }
}

fn bad_archive_params() -> Value {
    json!({"version":"2.0.0", "package_b64": STANDARD.encode(b"not an archive")})
}

const MISSING_SKILL: &str = "missing SKILL.md at the package root";

fn assert_rejected_attempt(
    store: &Store,
    mut before: BTreeMap<PathBuf, Option<Vec<u8>>>,
    actor: &str,
    kind: &str,
    authenticated: bool,
    version: &str,
    errors: Value,
) {
    let audit_path = Path::new("audit.jsonl");
    let prior_bytes = before.remove(audit_path).unwrap().unwrap();
    let mut after = snapshot(&store.root);
    let after_bytes = after.remove(audit_path).unwrap().unwrap();
    assert_eq!(after, before, "rejected submission changed non-audit state");
    let old_rows: Vec<Value> = std::str::from_utf8(&prior_bytes)
        .unwrap()
        .lines()
        .map(|row| serde_json::from_str(row).unwrap())
        .collect();
    let appended = after_bytes
        .strip_prefix(prior_bytes.as_slice())
        .expect("previous audit bytes changed");
    let row: Value = serde_json::from_slice(appended).expect("exactly one rejection row");
    expected_event(
        &row,
        old_rows.last().unwrap(),
        actor,
        kind,
        authenticated,
        "version.submit_rejected",
        &format!("?@{version}"),
        json!({"errors":errors}),
        &Value::Null,
    );
    let verify = Registry::open(&store.root).unwrap().verify().unwrap();
    assert_eq!(verify["ok"], true, "{verify}");
}

#[tokio::test]
async fn authenticated_http_invalid_package_appends_only_exact_rejection_audit() {
    let store = Store::new();
    let server = store.start().await;
    let bytes = package::pack(&package::Tree::from([(
        "README.md".into(),
        package::File {
            content: b"inert\n".to_vec(),
            executable: false,
        },
    )]))
    .unwrap();
    let before = snapshot(&store.root);
    let (status, body) = server
        .rpc(
            Some(&store.token),
            "submit",
            json!({
                "version":"1.0.0", "package_b64": STANDARD.encode(bytes)
            }),
        )
        .await;
    assert_eq!(status, 422, "{body}");
    assert_eq!(body["error"], "validation_failed");
    assert_eq!(body["report"]["errors"], json!([MISSING_SKILL]));
    assert_rejected_attempt(
        &store,
        before,
        "agent-writer",
        "agent",
        true,
        "1.0.0",
        json!([MISSING_SKILL]),
    );
}

#[tokio::test]
async fn authenticated_http_bad_archive_appends_only_rejection_audit() {
    let store = Store::new();
    let server = store.start().await;
    let before = snapshot(&store.root);
    let (status, body) = server
        .rpc(Some(&store.token), "submit", bad_archive_params())
        .await;
    assert_eq!(status, 422, "{body}");
    assert_eq!(body["error"], "validation_failed");
    assert!(body["message"]
        .as_str()
        .unwrap()
        .starts_with("unreadable package archive:"));
    assert_rejected_attempt(
        &store,
        before,
        "agent-writer",
        "agent",
        true,
        "2.0.0",
        json!([body["message"]]),
    );
}

#[test]
fn local_cli_rejection_appends_only_exact_rejection_audit() {
    let store = Store::new();
    let package = store.temp.path().join("invalid-content");
    fs::create_dir(&package).unwrap();
    fs::write(package.join("README.md"), b"inert\n").unwrap();
    let before = snapshot(&store.root);
    let output = std::process::Command::new(env!("CARGO_BIN_EXE_skillstore-rust"))
        .arg("--store")
        .arg(&store.root)
        .args(["--actor", "local-writer", "--kind", "service", "submit"])
        .arg(&package)
        .args([
            "1.2.3",
            "--source",
            "https://example.invalid/fixture",
            "--revision",
            "fixture",
        ])
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2), "{:?}", output);
    assert!(String::from_utf8_lossy(&output.stderr).contains(MISSING_SKILL));
    assert_rejected_attempt(
        &store,
        before,
        "local-writer",
        "service",
        false,
        "1.2.3",
        json!([MISSING_SKILL]),
    );
}

#[tokio::test]
async fn authenticated_submission_cannot_recover_or_audit_while_writer_lock_is_held() {
    use rustix::fs::{flock, FlockOperation};
    let store = Store::new();
    let server = store.start().await;
    store.seed_pending();
    let held = fs::File::open(store.root.join(".lock")).unwrap();
    flock(&held, FlockOperation::NonBlockingLockExclusive).unwrap();
    let before = snapshot(&store.root);
    for params in [submit_params(), bad_archive_params()] {
        let (status, body) = server.rpc(Some(&store.token), "submit", params).await;
        assert_eq!(status, 409, "{body}");
        assert_eq!(body["error"], "conflict");
        assert_eq!(snapshot(&store.root), before);
    }
    flock(&held, FlockOperation::Unlock).unwrap();
    let (status, body) = server
        .rpc(Some(&store.token), "submit", submit_params())
        .await;
    assert_eq!(status, 200, "{body}");
}

#[tokio::test]
async fn invalid_registry_config_cannot_receive_rejection_audit() {
    let store = Store::new();
    let server = store.start().await;
    let config = store.root.join("store.json");
    fs::write(config, b"{\"format\":99,\"store_id\":\"unsupported\"}\n").unwrap();
    let before = snapshot(&store.root);
    let (status, body) = server
        .rpc(Some(&store.token), "submit", bad_archive_params())
        .await;
    assert_ne!(status, 422, "{body}");
    assert_eq!(snapshot(&store.root), before);
}
