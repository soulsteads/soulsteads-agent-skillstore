//! Loopback-only synthetic HTTP transport fixture around the actual SQLite
//! marketplace repository. No production router, credential or package APIs.
#![cfg(any(target_os = "linux", target_os = "macos"))]
#![forbid(unsafe_code)]

#[allow(dead_code)]
#[path = "support/tenant_authority.rs"]
mod authority;
#[allow(dead_code)]
#[path = "support/marketplace_fixture.rs"]
mod fixtures;
#[allow(dead_code)]
#[path = "support/marketplace.rs"]
mod marketplace;

use authority::{Error, Scope, VerifiedSubject};
use fixtures::*;
use http_body_util::{BodyExt, Full, Limited};
use hyper::{
    body::{Bytes, Incoming},
    header::{AUTHORIZATION, CACHE_CONTROL, CONTENT_TYPE},
    server::conn::http1,
    service::service_fn,
    Method, Request, Response, StatusCode,
};
use hyper_util::rt::TokioIo;
use marketplace::*;
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    convert::Infallible,
    net::Ipv4Addr,
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::{
    net::TcpListener,
    task::{JoinHandle, JoinSet},
};

const BODY_LIMIT: usize = 4096;

#[derive(Clone, Copy)]
struct Session {
    subject: VerifiedSubject,
    scope: Scope,
    stamp: SessionStamp,
    team: &'static str,
    name: &'static str,
}

struct FixtureState {
    fixture: Fixture,
    sessions: HashMap<[u8; 32], Session>,
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn decode<const N: usize>(raw: &str) -> std::result::Result<[u8; N], StatusCode> {
    if raw.len() != N * 2
        || !raw
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
    {
        return Err(StatusCode::BAD_REQUEST);
    }
    let mut decoded = [0; N];
    for (i, byte) in decoded.iter_mut().enumerate() {
        *byte =
            u8::from_str_radix(&raw[i * 2..i * 2 + 2], 16).map_err(|_| StatusCode::BAD_REQUEST)?;
    }
    Ok(decoded)
}

fn digest(token: &str) -> [u8; 32] {
    Sha256::digest(token.as_bytes()).into()
}

fn token_digest(headers: &hyper::HeaderMap) -> std::result::Result<[u8; 32], StatusCode> {
    let mut auth = headers.get_all(AUTHORIZATION).iter();
    let raw = auth
        .next()
        .and_then(|v| v.to_str().ok())
        .ok_or(StatusCode::UNAUTHORIZED)?;
    if auth.next().is_some() {
        return Err(StatusCode::UNAUTHORIZED);
    }
    let token = raw
        .strip_prefix("Bearer ")
        .ok_or(StatusCode::UNAUTHORIZED)?;
    decode::<32>(token).map_err(|_| StatusCode::UNAUTHORIZED)?;
    Ok(digest(token))
}

impl FixtureState {
    // Host fixture issues a session only for a pre-authenticated synthetic
    // subject. No login endpoint, caller-selected principal or real account.
    fn session(
        &mut self,
        subject: VerifiedSubject,
        scope: Scope,
        team: &'static str,
        name: &'static str,
    ) -> String {
        let stamp = self.fixture.market.session_stamp(subject, scope).unwrap();
        let mut bytes = [0; 32];
        getrandom::fill(&mut bytes).unwrap();
        let token = hex(&bytes);
        assert!(self
            .sessions
            .insert(
                digest(&token),
                Session {
                    subject,
                    scope,
                    stamp,
                    team,
                    name
                }
            )
            .is_none());
        token
    }

    fn current(&mut self, key: [u8; 32]) -> std::result::Result<Session, StatusCode> {
        let session = *self.sessions.get(&key).ok_or(StatusCode::UNAUTHORIZED)?;
        match self
            .fixture
            .market
            .session_stamp(session.subject, session.scope)
        {
            Ok(stamp) if stamp == session.stamp => Ok(session),
            Ok(_) | Err(Error::Refused) => {
                self.sessions.remove(&key);
                Err(StatusCode::UNAUTHORIZED)
            }
            Err(e) => Err(status(e)),
        }
    }
}

fn status(error: Error) -> StatusCode {
    match error {
        Error::Refused => StatusCode::FORBIDDEN,
        Error::Conflict => StatusCode::CONFLICT,
        Error::InvalidStore | Error::Storage => StatusCode::SERVICE_UNAVAILABLE,
    }
}

type HttpResponse = Response<Full<Bytes>>;
type HttpResult = std::result::Result<HttpResponse, StatusCode>;

fn response(code: StatusCode, value: Value) -> HttpResponse {
    Response::builder()
        .status(code)
        .header(CACHE_CONTROL, "no-store")
        .header(CONTENT_TYPE, "application/json")
        .body(Full::new(Bytes::from(value.to_string())))
        .unwrap()
}
fn metadata_value(meta: Metadata) -> Value {
    json!({
        "publisher_id": hex(&meta.publisher.0),
        "package_id": hex(&meta.package.0),
        "revision_id": hex(&meta.revision.0),
        "name": meta.name, "version": meta.version, "digest": hex(&meta.digest),
        "declared_compatibility": {"minimum_harness": meta.min_harness},
        "declared_permissions": {
            "file_read": meta.permissions.file_read, "file_write": meta.permissions.file_write,
            "network": meta.permissions.network, "process": meta.permissions.process
        }
    })
}
fn detail_value(detail: Detail) -> Value {
    // Evidence derives from joined persisted review/publication rows,
    // including digest equality and distinct reviewer validation.
    json!({
        "metadata": metadata_value(detail.metadata),
        "publications": detail.publications.into_iter().map(|p| json!({
            "visibility": p.visibility, "publisher_id": hex(&p.publisher.0),
            "reviewed_digest": hex(&p.reviewed_digest), "independent_review": true
        })).collect::<Vec<_>>()
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ItemRequest {
    package_id: String,
    revision_id: String,
}
impl ItemRequest {
    fn ids(&self) -> std::result::Result<(PackageId, RevisionId), StatusCode> {
        Ok((
            PackageId(decode(&self.package_id)?),
            RevisionId(decode(&self.revision_id)?),
        ))
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PublicItemRequest {
    publisher_id: String,
    item: ItemRequest,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ArtifactRequest {
    package_id: String,
    revision_id: String,
    digest: String,
}
impl ArtifactRequest {
    fn exact(&self) -> std::result::Result<Artifact, StatusCode> {
        Ok(Artifact {
            package: PackageId(decode(&self.package_id)?),
            revision: RevisionId(decode(&self.revision_id)?),
            digest: decode(&self.digest)?,
        })
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ReviewRequest {
    artifact: ArtifactRequest,
    review_id: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PublishRequest {
    artifact: ArtifactRequest,
    review_id: String,
    visibility: String,
}

fn parse<T: serde::de::DeserializeOwned>(body: &[u8]) -> std::result::Result<T, StatusCode> {
    serde_json::from_slice(body).map_err(|_| StatusCode::BAD_REQUEST)
}

fn dispatch(
    state: &mut FixtureState,
    method: Method,
    path: &str,
    headers: &hyper::HeaderMap,
    body: &[u8],
) -> HttpResult {
    // Completely separate local public metadata preview. It has no session
    // minting, private catalogue, package access or dispatch interface.
    match (method.clone(), path) {
        (Method::GET, "/fixture/public/catalog") => {
            let items = state.fixture.market.public_preview().map_err(status)?;
            return Ok(response(
                StatusCode::OK,
                json!({"items": items.into_iter().map(metadata_value).collect::<Vec<_>>()}),
            ));
        }
        (Method::POST, "/fixture/public/detail") => {
            let input: PublicItemRequest = parse(body)?;
            let (package, revision) = input.item.ids()?;
            let publisher = PublisherId(decode(&input.publisher_id)?);
            let detail = state
                .fixture
                .market
                .public_detail(publisher, package, revision)
                .map_err(status)?
                .ok_or(StatusCode::NOT_FOUND)?;
            return Ok(response(StatusCode::OK, detail_value(detail)));
        }
        _ => {}
    }
    // The fixture scope is selected by the host-issued session, never by a
    // request header, tenant label, query string, or request body.
    let session = state.current(token_digest(headers)?)?;
    let market = &mut state.fixture.market;
    match (method, path) {
        (Method::GET, "/fixture/session") => Ok(response(
            StatusCode::OK,
            json!({
                "team": session.team, "name": session.name
            }),
        )),
        (Method::GET, "/fixture/team/catalog") => {
            let items = market
                .team_catalog(session.subject, session.scope)
                .map_err(status)?;
            Ok(response(
                StatusCode::OK,
                json!({"items": items.into_iter().map(metadata_value).collect::<Vec<_>>()}),
            ))
        }
        (Method::POST, "/fixture/team/detail") => {
            let input: ItemRequest = parse(body)?;
            let (package, revision) = input.ids()?;
            let detail = market
                .team_detail(session.subject, session.scope, package, revision)
                .map_err(status)?
                .ok_or(StatusCode::NOT_FOUND)?;
            Ok(response(StatusCode::OK, detail_value(detail)))
        }
        (Method::POST, "/fixture/team/review") => {
            let input: ReviewRequest = parse(body)?;
            market
                .approve(
                    session.subject,
                    session.scope,
                    input.artifact.exact()?,
                    ReviewId(decode(&input.review_id)?),
                )
                .map_err(status)?;
            Ok(response(StatusCode::CREATED, json!({"reviewed": true})))
        }
        (Method::POST, "/fixture/team/publish") => {
            let input: PublishRequest = parse(body)?;
            let visibility = match input.visibility.as_str() {
                "team" => Visibility::Team,
                "public" => Visibility::Public,
                _ => return Err(StatusCode::BAD_REQUEST),
            };
            market
                .publish(
                    session.subject,
                    session.scope,
                    input.artifact.exact()?,
                    ReviewId(decode(&input.review_id)?),
                    visibility,
                )
                .map_err(status)?;
            Ok(response(
                StatusCode::CREATED,
                json!({"published": input.visibility}),
            ))
        }
        _ => Err(StatusCode::NOT_FOUND),
    }
}

async fn route(state: Arc<Mutex<FixtureState>>, request: Request<Incoming>) -> HttpResponse {
    let outcome = async {
        let (parts, body) = request.into_parts();
        if parts.uri.query().is_some() {
            return Err(StatusCode::BAD_REQUEST);
        }
        if parts.method == Method::POST
            && parts
                .headers
                .get(CONTENT_TYPE)
                .and_then(|v| v.to_str().ok())
                != Some("application/json")
        {
            return Err(StatusCode::UNSUPPORTED_MEDIA_TYPE);
        }
        let body = Limited::new(body, BODY_LIMIT)
            .collect()
            .await
            .map_err(|_| StatusCode::PAYLOAD_TOO_LARGE)?
            .to_bytes();
        if parts.method == Method::GET && !body.is_empty() {
            return Err(StatusCode::BAD_REQUEST);
        }
        // All fixture writes (including host-only grant changes) use this
        // single mutex. Session revalidation and the actual repository
        // transition cannot interleave with another fixture request/host
        // write. The repository itself independently rechecks authority.
        let mut state = state.lock().map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        dispatch(
            &mut state,
            parts.method,
            parts.uri.path(),
            &parts.headers,
            &body,
        )
    }
    .await;
    outcome.unwrap_or_else(|code| response(code, json!({"error": "request refused"})))
}

struct Server {
    base: String,
    state: Arc<Mutex<FixtureState>>,
    task: JoinHandle<()>,
}

impl Server {
    async fn start() -> Self {
        let mut fixture = Fixture::new();
        fixture.submit_both();
        fixture.grant_both();
        fixture
            .market
            .submit(A_PUBLISHER, A, sample(ART_A2, AP, Version(2, 0, 0)))
            .unwrap();
        let state = Arc::new(Mutex::new(FixtureState {
            fixture,
            sessions: HashMap::new(),
        }));
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let shared = state.clone();
        let task = tokio::spawn(async move {
            let mut connections = JoinSet::new();
            loop {
                tokio::select! {
                    accepted = listener.accept() => {
                        let Ok((socket, _)) = accepted else { break };
                        let state = shared.clone();
                        connections.spawn(async move {
                            let service = service_fn(move |request| {
                                let state = state.clone();
                                async move { Ok::<_, Infallible>(route(state, request).await) }
                            });
                            let _ = http1::Builder::new().serve_connection(TokioIo::new(socket), service).await;
                        });
                    }
                    _ = connections.join_next(), if !connections.is_empty() => {}
                }
            }
        });
        Self { base, state, task }
    }

    fn session(
        &self,
        subject: VerifiedSubject,
        scope: Scope,
        team: &'static str,
        name: &'static str,
    ) -> String {
        self.state
            .lock()
            .unwrap()
            .session(subject, scope, team, name)
    }
    fn mutate<R>(&self, f: impl FnOnce(&mut Marketplace) -> R) -> R {
        f(&mut self.state.lock().unwrap().fixture.market)
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        self.task.abort();
    }
}

fn client() -> reqwest::Client {
    reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(5))
        .build()
        .unwrap()
}

async fn request(
    server: &Server,
    client: &reqwest::Client,
    path: &str,
    token: Option<&str>,
    body: Option<Value>,
    expected: StatusCode,
) -> Value {
    let url = format!("{}{path}", server.base);
    let mut request = if let Some(body) = body {
        client.post(url).json(&body)
    } else {
        client.get(url)
    };
    if let Some(token) = token {
        request = request.bearer_auth(token);
    }
    let reply = request.send().await.expect("loopback fixture HTTP");
    assert_eq!(reply.status(), expected, "fixture route {path}");
    assert_eq!(reply.headers()[CACHE_CONTROL], "no-store");
    reply.json().await.unwrap()
}

fn item(artifact: Artifact) -> Value {
    json!({"package_id":hex(&artifact.package.0),"revision_id":hex(&artifact.revision.0)})
}
fn public_item(publisher: PublisherId, artifact: Artifact) -> Value {
    json!({"publisher_id":hex(&publisher.0),"item":item(artifact)})
}
fn review(artifact: Artifact, approval: ReviewId) -> Value {
    json!({"artifact":{
        "package_id":hex(&artifact.package.0),"revision_id":hex(&artifact.revision.0),
        "digest":hex(&artifact.digest)
    },"review_id":hex(&approval.0)})
}
fn publish(artifact: Artifact, approval: ReviewId, visibility: &str) -> Value {
    let mut body = review(artifact, approval);
    body["visibility"] = json!(visibility);
    body
}

fn assert_detail(
    detail: &Value,
    publisher: PublisherId,
    artifact: Artifact,
    version: &str,
    visibility: &str,
) {
    let meta = &detail["metadata"];
    assert_eq!(meta["publisher_id"], hex(&publisher.0));
    assert_eq!(meta["package_id"], hex(&artifact.package.0));
    assert_eq!(meta["revision_id"], hex(&artifact.revision.0));
    assert_eq!(meta["name"], "same-skill");
    assert_eq!(meta["version"], version);
    assert_eq!(meta["digest"], hex(&artifact.digest));
    assert_eq!(meta["declared_compatibility"]["minimum_harness"], "0.3.0");
    assert_eq!(
        meta["declared_permissions"],
        json!({"file_read":true,"file_write":false,"network":true,"process":false})
    );
    let publications = detail["publications"].as_array().unwrap();
    assert!(publications.iter().any(|p| p
        == &json!({
            "visibility":visibility,"publisher_id":hex(&publisher.0),
            "reviewed_digest":hex(&artifact.digest),"independent_review":true
        })));
    for forbidden in [
        "tenant_id",
        "workspace_id",
        "reviewer_membership",
        "grant_generation",
        "package_path",
        "credential",
        "payload",
    ] {
        assert!(!detail.to_string().contains(forbidden));
    }
}

#[tokio::test]
async fn two_named_teams_review_publish_and_read_private_or_explicit_public_metadata() {
    let server = Server::start().await;
    let c = client();
    let ap = server.session(A_PUBLISHER, A, "Cedar team", "Cedar publisher");
    let bp = server.session(B_PUBLISHER, B, "Maple team", "Maple publisher");
    let ar = server.session(A_REVIEWER, A, "Cedar team", "Cedar reviewer");
    let br = server.session(B_REVIEWER, B, "Maple team", "Maple reviewer");
    let av = server.session(A_READER, A, "Cedar team", "Cedar reader");
    let bv = server.session(B_READER, B, "Maple team", "Maple reader");
    let ok = StatusCode::OK;
    let denied = StatusCode::FORBIDDEN;
    let made = StatusCode::CREATED;

    assert_eq!(
        request(&server, &c, "/fixture/session", Some(&ap), None, ok).await,
        json!({"team":"Cedar team","name":"Cedar publisher"})
    );
    assert_eq!(
        request(&server, &c, "/fixture/session", Some(&bp), None, ok).await,
        json!({"team":"Maple team","name":"Maple publisher"})
    );
    request(
        &server,
        &c,
        "/fixture/team/catalog",
        None,
        None,
        StatusCode::UNAUTHORIZED,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/catalog",
        Some(&ap),
        None,
        denied,
    )
    .await;
    assert_eq!(
        request(&server, &c, "/fixture/team/catalog", Some(&av), None, ok).await,
        json!({"items":[]})
    );
    request(
        &server,
        &c,
        "/fixture/team/review",
        Some(&av),
        Some(review(ART_A, REVIEW_A)),
        denied,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/review",
        Some(&ap),
        Some(review(ART_A, REVIEW_A)),
        denied,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/review",
        Some(&ar),
        Some(review(ART_B, REVIEW_B)),
        denied,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/publish",
        Some(&ap),
        Some(publish(ART_A, REVIEW_A, "public")),
        denied,
    )
    .await;
    let mut forged = review(ART_A, REVIEW_A);
    forged["tenant"] = json!("Maple team");
    request(
        &server,
        &c,
        "/fixture/team/review",
        Some(&ar),
        Some(forged),
        StatusCode::BAD_REQUEST,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/review",
        Some(&ar),
        Some(review(ART_A, REVIEW_A)),
        made,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/review",
        Some(&br),
        Some(review(ART_B, REVIEW_B)),
        made,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/detail",
        Some(&av),
        Some(item(ART_A)),
        StatusCode::NOT_FOUND,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/publish",
        Some(&ar),
        Some(publish(ART_A, REVIEW_A, "team")),
        denied,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/publish",
        Some(&av),
        Some(publish(ART_A, REVIEW_A, "team")),
        denied,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/publish",
        Some(&ap),
        Some(publish(ART_B, REVIEW_B, "team")),
        denied,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/publish",
        Some(&ap),
        Some(publish(ART_A, REVIEW_A, "team")),
        made,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/publish",
        Some(&bp),
        Some(publish(ART_B, REVIEW_B, "team")),
        made,
    )
    .await;

    let cedar = request(&server, &c, "/fixture/team/catalog", Some(&av), None, ok).await;
    let maple = request(&server, &c, "/fixture/team/catalog", Some(&bv), None, ok).await;
    assert_eq!(cedar["items"].as_array().unwrap().len(), 1);
    assert_eq!(maple["items"].as_array().unwrap().len(), 1);
    assert_eq!(cedar["items"][0]["name"], maple["items"][0]["name"]);
    assert_eq!(cedar["items"][0]["version"], maple["items"][0]["version"]);
    assert_ne!(
        cedar["items"][0]["publisher_id"],
        maple["items"][0]["publisher_id"]
    );
    let detail = request(
        &server,
        &c,
        "/fixture/team/detail",
        Some(&av),
        Some(item(ART_A)),
        ok,
    )
    .await;
    assert_detail(&detail, AP, ART_A, "1.0.0", "team");
    let detail = request(
        &server,
        &c,
        "/fixture/team/detail",
        Some(&bv),
        Some(item(ART_B)),
        ok,
    )
    .await;
    assert_detail(&detail, BP, ART_B, "1.0.0", "team");
    request(
        &server,
        &c,
        "/fixture/team/detail",
        Some(&ap),
        Some(item(ART_A)),
        denied,
    )
    .await;
    let foreign = request(
        &server,
        &c,
        "/fixture/team/detail",
        Some(&av),
        Some(item(ART_B)),
        StatusCode::NOT_FOUND,
    )
    .await;
    let unknown = Artifact {
        package: PackageId([199; 16]),
        ..ART_B
    };
    assert_eq!(
        foreign,
        request(
            &server,
            &c,
            "/fixture/team/detail",
            Some(&av),
            Some(item(unknown)),
            StatusCode::NOT_FOUND
        )
        .await
    );
    assert_eq!(
        request(&server, &c, "/fixture/public/catalog", None, None, ok).await,
        json!({"items":[]})
    );
    request(
        &server,
        &c,
        "/fixture/public/detail",
        None,
        Some(public_item(BP, ART_B)),
        StatusCode::NOT_FOUND,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/publish",
        Some(&ap),
        Some(publish(ART_A, REVIEW_A, "public")),
        made,
    )
    .await;

    let public = request(&server, &c, "/fixture/public/catalog", None, None, ok).await;
    assert_eq!(public["items"].as_array().unwrap().len(), 1);
    assert_eq!(public["items"][0]["publisher_id"], hex(&AP.0));
    let detail = request(
        &server,
        &c,
        "/fixture/public/detail",
        None,
        Some(public_item(AP, ART_A)),
        ok,
    )
    .await;
    assert_detail(&detail, AP, ART_A, "1.0.0", "public");
    assert_eq!(detail["publications"].as_array().unwrap().len(), 1);
    request(
        &server,
        &c,
        "/fixture/public/detail",
        None,
        Some(public_item(BP, ART_B)),
        StatusCode::NOT_FOUND,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/public/detail",
        None,
        Some(public_item(AP, ART_B)),
        StatusCode::NOT_FOUND,
    )
    .await;
    // Public visibility does not grant team membership or package access.
    request(
        &server,
        &c,
        "/fixture/team/detail",
        Some(&bv),
        Some(item(ART_A)),
        StatusCode::NOT_FOUND,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/package",
        Some(&av),
        None,
        StatusCode::NOT_FOUND,
    )
    .await;
}

#[tokio::test]
async fn old_reviewer_session_and_review_decision_do_not_survive_regrant() {
    let server = Server::start().await;
    let c = client();
    let publisher = server.session(A_PUBLISHER, A, "Cedar team", "Cedar publisher");
    let old_reviewer = server.session(A_REVIEWER, A, "Cedar team", "Cedar reviewer");
    let reader = server.session(A_READER, A, "Cedar team", "Cedar reader");
    request(
        &server,
        &c,
        "/fixture/team/review",
        Some(&old_reviewer),
        Some(review(ART_A2, REVIEW_A)),
        StatusCode::CREATED,
    )
    .await;
    assert_eq!(
        server.mutate(|m| m.reviewer_grant(A_ADMIN, A, A_REVIEWER_MEM, 1, false)),
        Ok(2)
    );
    request(
        &server,
        &c,
        "/fixture/team/review",
        Some(&old_reviewer),
        Some(review(ART_A2, REVIEW_FRESH)),
        StatusCode::UNAUTHORIZED,
    )
    .await;
    assert_eq!(
        server.mutate(|m| m.reviewer_grant(A_ADMIN, A, A_REVIEWER_MEM, 2, true)),
        Ok(3)
    );
    request(
        &server,
        &c,
        "/fixture/session",
        Some(&old_reviewer),
        None,
        StatusCode::UNAUTHORIZED,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/publish",
        Some(&publisher),
        Some(publish(ART_A2, REVIEW_A, "public")),
        StatusCode::FORBIDDEN,
    )
    .await;
    let new_reviewer = server.session(A_REVIEWER, A, "Cedar team", "Cedar reviewer");
    request(
        &server,
        &c,
        "/fixture/team/review",
        Some(&new_reviewer),
        Some(review(ART_A2, REVIEW_FRESH)),
        StatusCode::CREATED,
    )
    .await;
    assert_eq!(
        server.mutate(|m| m
            .authority
            .change_member(A_ADMIN, A, A_REVIEWER_MEM, 1, REVOKED)),
        Ok(2)
    );
    assert_eq!(
        server.mutate(|m| m
            .authority
            .change_member(A_ADMIN, A, A_REVIEWER_MEM, 2, NO_CATALOG)),
        Ok(3)
    );
    request(
        &server,
        &c,
        "/fixture/team/review",
        Some(&new_reviewer),
        Some(review(ART_A2, REVIEW_NEXT)),
        StatusCode::UNAUTHORIZED,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/publish",
        Some(&publisher),
        Some(publish(ART_A2, REVIEW_FRESH, "public")),
        StatusCode::FORBIDDEN,
    )
    .await;
    let current = server.session(A_REVIEWER, A, "Cedar team", "Cedar reviewer");
    request(
        &server,
        &c,
        "/fixture/team/review",
        Some(&current),
        Some(review(ART_A2, REVIEW_NEXT)),
        StatusCode::CREATED,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/publish",
        Some(&publisher),
        Some(publish(ART_A2, REVIEW_NEXT, "public")),
        StatusCode::CREATED,
    )
    .await;
    let detail = request(
        &server,
        &c,
        "/fixture/team/detail",
        Some(&reader),
        Some(item(ART_A2)),
        StatusCode::OK,
    )
    .await;
    assert_detail(&detail, AP, ART_A2, "2.0.0", "public");
    assert_eq!(
        server.mutate(|m| m
            .authority
            .change_member(A_ADMIN, A, A_READER_MEM, 1, REVOKED)),
        Ok(2)
    );
    request(
        &server,
        &c,
        "/fixture/team/catalog",
        Some(&reader),
        None,
        StatusCode::UNAUTHORIZED,
    )
    .await;
    request(
        &server,
        &c,
        "/fixture/team/detail",
        Some(&reader),
        Some(item(ART_A2)),
        StatusCode::UNAUTHORIZED,
    )
    .await;
    let detail = request(
        &server,
        &c,
        "/fixture/public/detail",
        None,
        Some(public_item(AP, ART_A2)),
        StatusCode::OK,
    )
    .await;
    assert_detail(&detail, AP, ART_A2, "2.0.0", "public");
}
