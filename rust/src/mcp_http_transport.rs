//! Dedicated loopback listener for Skillstore's authenticated Streamable HTTP MCP.
//!
//! HTTP framing, connection limits, and per-request auth are here. Policy,
//! protocol negotiation, dispatch, and response framing belong to rmcp.

pub use crate::mcp_http_rpc::Dispatcher;
use crate::mcp_http_rpc::{SkillsDispatcher, SkillstoreMcp, MAX_BODY};
use crate::mcp_json_span::{self as json_span, Span};
use crate::mcp_skills::{ExactFrontmatter, MAX_ENTRY, PAGE_SIZE};
use http_body_util::{combinators::BoxBody, BodyExt, Full, Limited};
use hyper::{
    body::{Bytes, Incoming},
    server::conn::http1,
    service::service_fn,
    Request, Response,
};
use hyper_util::rt::{TokioIo, TokioTimer};
use rmcp::transport::streamable_http_server::{
    session::local::LocalSessionManager, StreamableHttpServerConfig, StreamableHttpService,
};
use std::{
    collections::HashSet,
    convert::Infallible,
    io,
    net::{Ipv4Addr, SocketAddr},
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::{net::TcpListener, sync::Semaphore};

const MAX_CONNECTIONS: usize = 8;
const HEADER_BYTES: usize = 16 * 1024;
const HEADERS: usize = 40;
const READ_TIMEOUT: Duration = Duration::from_secs(10);
const CONNECTION_TIMEOUT: Duration = Duration::from_secs(45);

pub type Authorizer = dyn Fn(&str) -> bool + Send + Sync;

#[derive(Clone)]
struct Callbacks {
    authorize: Arc<Authorizer>,
    sdk: StreamableHttpService<SkillstoreMcp, LocalSessionManager>,
    jobs: Arc<Semaphore>,
}

pub struct McpHttpServer {
    listener: TcpListener,
    version: Arc<str>,
}

impl McpHttpServer {
    pub async fn bind(port: u16, version: String) -> io::Result<Self> {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, port)).await?;
        Ok(Self {
            listener,
            version: version.into(),
        })
    }

    pub fn local_addr(&self) -> io::Result<SocketAddr> {
        self.listener.local_addr()
    }

    pub(crate) async fn serve(
        self,
        authorize: Arc<Authorizer>,
        catalog: Arc<Dispatcher>,
        skills: Option<Arc<SkillsDispatcher>>,
    ) -> io::Result<()> {
        let port = self.local_addr()?.port();
        let jobs = Arc::new(Semaphore::new(MAX_CONNECTIONS));
        let handler = SkillstoreMcp {
            catalog,
            skills,
            version: self.version,
            jobs: jobs.clone(),
        };
        let sdk = StreamableHttpService::new(
            move || Ok(handler.clone()),
            Arc::new(LocalSessionManager::default()),
            StreamableHttpServerConfig::default()
                .with_allowed_hosts([format!("localhost:{port}"), format!("127.0.0.1:{port}")])
                .enforce_origin_validation()
                .with_legacy_session_mode(false)
                .with_json_response(true)
                .with_max_request_body_bytes(MAX_BODY),
        );
        let callbacks = Callbacks {
            authorize,
            sdk,
            jobs,
        };
        let connections = Arc::new(Semaphore::new(MAX_CONNECTIONS));
        loop {
            let connection = connections
                .clone()
                .acquire_owned()
                .await
                .expect("server owns connection semaphore");
            let (stream, peer) = self.listener.accept().await?;
            if !peer.ip().is_loopback() {
                continue;
            }
            let callbacks = callbacks.clone();
            tokio::spawn(async move {
                let service = service_fn(move |req| handle(req, port, callbacks.clone()));
                let mut builder = http1::Builder::new();
                builder
                    .keep_alive(false)
                    .max_headers(HEADERS)
                    .max_buf_size(HEADER_BYTES)
                    .timer(TokioTimer::new())
                    .header_read_timeout(READ_TIMEOUT);
                let _ = tokio::time::timeout(
                    CONNECTION_TIMEOUT,
                    builder.serve_connection(TokioIo::new(stream), service),
                )
                .await;
                drop(connection);
            });
        }
    }
}

type ResponseBody = Response<BoxBody<Bytes, Infallible>>;

// Keep the stock SDK's parsing, negotiation, dispatch, and JSON-RPC envelope.
// The SDK models frontmatter as Value, which cannot carry arbitrary integers
// without changing JSON decoding throughout the process. Carry only exact
// outgoing frontmatter out-of-band, tied to this one admitted HTTP request.
const MAX_SKILLS_RESPONSE: usize = PAGE_SIZE * MAX_ENTRY + 64 * 1024;

#[derive(Clone, Default)]
pub(crate) struct ExactSkillResponse(Arc<Mutex<Option<ExactProjection>>>);

struct ExactProjection {
    method: &'static str,
    entries: ExactFrontmatter,
}

impl ExactSkillResponse {
    pub(crate) fn record(&self, method: &'static str, entries: ExactFrontmatter) -> Result<(), ()> {
        if !matches!(method, "skills/get" | "skills/list") {
            return Err(());
        }
        let mut slot = self.0.lock().map_err(|_| ())?;
        if slot.is_some() {
            return Err(());
        }
        *slot = Some(ExactProjection { method, entries });
        Ok(())
    }

    async fn finish(&self, response: ResponseBody) -> Result<ResponseBody, ()> {
        let exact = self.0.lock().map_err(|_| ())?.take();
        let Some(exact) = exact else {
            return Ok(response);
        };
        if !response.status().is_success() {
            return Ok(response);
        }
        let (mut parts, body) = response.into_parts();
        if parts.status != hyper::StatusCode::OK
            || single(&parts.headers, "Content-Type") != Some("application/json")
            || parts.headers.contains_key("Content-Encoding")
        {
            return Err(());
        }
        let body = Limited::new(body, MAX_SKILLS_RESPONSE)
            .collect()
            .await
            .map_err(|_| ())?
            .to_bytes();
        let bytes = exact.encode(&body)?;
        parts
            .headers
            .insert(hyper::header::CONTENT_LENGTH, bytes.len().into());
        Ok(Response::from_parts(
            parts,
            Full::new(Bytes::from(bytes)).boxed(),
        ))
    }
}

impl ExactProjection {
    fn encode(mut self, body: &[u8]) -> Result<Vec<u8>, ()> {
        let envelope = json_span::object(body, 0..body.len())?;
        if envelope.get("jsonrpc").map(|span| &body[span.clone()]) != Some(b"\"2.0\"")
            || !envelope.contains_key("id")
        {
            return Err(());
        }
        // A handler can record before SDK result validation runs. If the SDK
        // declined the result, retain its original JSON-RPC error.
        if envelope.contains_key("error") && !envelope.contains_key("result") {
            return Ok(body.to_vec());
        }
        let result = json_span::object(body, envelope.get("result").ok_or(())?.clone())?;
        let entries = match self.method {
            "skills/get" if self.entries.len() == 1 => vec![result.get("skill").ok_or(())?.clone()],
            "skills/list" => json_span::array(body, result.get("skills").ok_or(())?.clone())?,
            _ => return Err(()),
        };
        if entries.len() > PAGE_SIZE || envelope.contains_key("error") {
            return Err(());
        }
        let mut seen = HashSet::new();
        let mut patches: Vec<(Span, Vec<u8>)> = Vec::new();
        for span in entries {
            let entry = json_span::object(body, span)?;
            let uri: String = serde_json::from_slice(&body[entry.get("uri").ok_or(())?.clone()])
                .map_err(|_| ())?;
            if let Some(frontmatter) = self.entries.remove(&uri) {
                let slot = entry.get("frontmatter").ok_or(())?.clone();
                if body.get(slot.start) != Some(&b'{') {
                    return Err(());
                }
                patches.push((slot, frontmatter));
            }
            if !seen.insert(uri) {
                return Err(());
            }
        }
        if !self.entries.is_empty() {
            return Err(());
        }
        patches.sort_unstable_by_key(|(span, _)| span.start);
        let mut cursor = 0;
        let mut bytes = Vec::with_capacity(body.len());
        for (span, exact) in patches {
            bytes.extend_from_slice(body.get(cursor..span.start).ok_or(())?);
            bytes.extend_from_slice(&exact);
            cursor = span.end;
        }
        bytes.extend_from_slice(body.get(cursor..).ok_or(())?);
        (bytes.len() <= MAX_SKILLS_RESPONSE)
            .then_some(bytes)
            .ok_or(())
    }
}

fn empty(status: u16, extra: Option<(&str, &str)>) -> ResponseBody {
    let mut response = Response::builder()
        .status(status)
        .header("Cache-Control", "no-store")
        .header("Content-Length", "0");
    if let Some((key, value)) = extra {
        response = response.header(key, value);
    }
    response
        .body(Full::new(Bytes::new()).boxed())
        .expect("fixed response headers")
}

fn single<'a>(headers: &'a hyper::HeaderMap, key: &str) -> Option<&'a str> {
    let values = headers.get_all(key);
    let mut items = values.iter();
    let value = items.next()?.to_str().ok()?;
    items.next().is_none().then_some(value)
}

async fn handle(
    request: Request<Incoming>,
    port: u16,
    callbacks: Callbacks,
) -> Result<ResponseBody, Infallible> {
    let (mut parts, body) = request.into_parts();
    let local = [format!("127.0.0.1:{port}"), format!("localhost:{port}")];
    if parts.headers.contains_key("Origin")
        || !single(&parts.headers, "Host").is_some_and(|host| {
            local
                .iter()
                .any(|candidate| candidate.eq_ignore_ascii_case(host))
        })
    {
        return Ok(empty(403, None));
    }
    if parts.uri.path_and_query().map(|uri| uri.as_str()) != Some("/mcp") {
        return Ok(empty(404, None));
    }
    let challenge = || empty(401, Some(("WWW-Authenticate", "Bearer")));
    let Some(token) = single(&parts.headers, "Authorization")
        .and_then(|header| header.strip_prefix("Bearer "))
        .map(str::trim)
        .filter(|token| !token.is_empty())
        .map(str::to_owned)
    else {
        return Ok(challenge());
    };
    let verify = callbacks.authorize;
    let slot = callbacks
        .jobs
        .acquire_owned()
        .await
        .expect("server owns work semaphore");
    let authorized = tokio::task::spawn_blocking(move || {
        let _slot = slot;
        verify(&token)
    })
    .await;
    match authorized {
        Ok(true) => {}
        Ok(false) => return Ok(challenge()),
        Err(_) => return Ok(empty(500, None)),
    }
    if parts.method != hyper::Method::POST {
        return Ok(empty(405, Some(("Allow", "POST"))));
    }
    if !single(&parts.headers, "Content-Type").is_some_and(|value| {
        value
            .split(';')
            .next()
            .unwrap_or_default()
            .trim()
            .eq_ignore_ascii_case("application/json")
    }) {
        return Ok(empty(415, None));
    }
    let Some(length) = single(&parts.headers, "Content-Length")
        .filter(|value| !value.is_empty() && value.bytes().all(|c| c.is_ascii_digit()))
    else {
        return Ok(empty(400, None));
    };
    if parts.headers.contains_key("Transfer-Encoding") {
        return Ok(empty(400, None));
    }
    let Ok(length) = length.parse::<usize>() else {
        return Ok(empty(413, None));
    };
    if length > MAX_BODY {
        return Ok(empty(413, None));
    }
    let bytes =
        match tokio::time::timeout(READ_TIMEOUT, Limited::new(body, MAX_BODY).collect()).await {
            Ok(Ok(body)) => body.to_bytes(),
            Ok(Err(_)) => return Ok(empty(400, None)),
            Err(_) => return Ok(empty(408, None)),
        };
    if bytes.len() != length {
        return Ok(empty(400, None));
    }
    // Never expose the bearer to SDK extensions or handlers.
    parts.headers.remove("Authorization");
    let exact = ExactSkillResponse::default();
    parts.extensions.insert(exact.clone());
    let response = callbacks
        .sdk
        .handle(Request::from_parts(parts, Full::new(bytes)))
        .await;
    let mut response = exact
        .finish(response)
        .await
        .unwrap_or_else(|()| empty(500, None));
    response.headers_mut().insert(
        "Cache-Control",
        hyper::header::HeaderValue::from_static("no-store"),
    );
    Ok(response)
}
#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    #[test]
    fn exact_frontmatter_is_used_only_for_the_matching_sdk_entry() {
        let projection = |method| ExactProjection {
            method,
            entries: ExactFrontmatter::from([(
                "skill://exact/SKILL.md".to_owned(),
                br#"{"metadata":{"count":18446744073709551617}}"#.to_vec(),
            )]),
        };
        let page = br#"{"jsonrpc":"2.0","id":"test-id","result":{"nextCursor":"next","skills":[{"uri":"skill://exact/SKILL.md","frontmatter":{"name":"scaffold"}},{"uri":"skill://ordinary/SKILL.md","frontmatter":{"quoted":"18446744073709551617"}}]}}"#;
        let bytes = projection("skills/list").encode(page).unwrap();
        let wire = std::str::from_utf8(&bytes).unwrap();
        assert!(wire.contains(r#""count":18446744073709551617"#));
        assert!(wire.contains(r#""quoted":"18446744073709551617""#));
        assert!(wire.contains(r#""id":"test-id""#) && wire.contains(r#""nextCursor":"next""#));
        assert!(!wire.contains("scaffold"));
        assert!(projection("skills/get").encode(page).is_err());
        let wrong = br#"{"jsonrpc":"2.0","id":1,"result":{"skill":{"uri":"skill://other/SKILL.md","frontmatter":{}}}}"#;
        assert!(projection("skills/get").encode(wrong).is_err());
        let duplicate = br#"{"jsonrpc":"2.0","id":1,"result":{"skills":[{"uri":"skill://exact/SKILL.md","frontmatter":{}},{"uri":"skill://exact/SKILL.md","frontmatter":{}}]}}"#;
        assert!(projection("skills/list").encode(duplicate).is_err());
        let sdk_error =
            br#"{"jsonrpc":"2.0","id":7,"error":{"code":-32603,"message":"invalid skill result"}}"#;
        assert_eq!(
            projection("skills/get").encode(sdk_error).unwrap(),
            sdk_error
        );
    }
    use std::sync::atomic::{AtomicUsize, Ordering};
    use tokio::{
        io::{AsyncReadExt, AsyncWriteExt},
        net::TcpStream,
        runtime::Builder,
    };

    async fn request(
        address: SocketAddr,
        host: &str,
        extras: &str,
        body: &str,
    ) -> (u16, String, String) {
        let mut stream = TcpStream::connect(address).await.unwrap();
        stream.write_all(format!("POST /mcp HTTP/1.1\r\nHost: {host}\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\nContent-Length: {}\r\nConnection: close\r\n{extras}\r\n{body}", body.len()).as_bytes()).await.unwrap();
        let mut reply = String::new();
        stream.read_to_string(&mut reply).await.unwrap();
        let (head, body) = reply.split_once("\r\n\r\n").unwrap();
        (
            head.split_whitespace().nth(1).unwrap().parse().unwrap(),
            head.to_ascii_lowercase(),
            body.into(),
        )
    }

    #[test]
    fn loopback_authenticated_admission_and_rpc() {
        Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
            let server = McpHttpServer::bind(0, "0.2.0".into()).await.unwrap();
            let addr = server.local_addr().unwrap();
            assert_eq!(addr.ip(), Ipv4Addr::LOCALHOST);
            let host = format!("localhost:{}", addr.port());
            let checked = Arc::new(AtomicUsize::new(0));
            let dispatched = Arc::new(AtomicUsize::new(0));
            let checked_for_auth = checked.clone();
            let dispatched_for_rpc = dispatched.clone();
            let task = tokio::spawn(server.serve(
                Arc::new(move |token| {
                    checked_for_auth.fetch_add(1, Ordering::SeqCst);
                    token == "local-fixture"
                }),
                Arc::new(move |method, _| {
                    assert_eq!(method, "skillstore_search");
                    dispatched_for_rpc.fetch_add(1, Ordering::SeqCst);
                    Ok(serde_json::json!([]))
                }),
                Some(Arc::new(|method, _| {
                    assert_eq!(method, "skills/list");
                    Ok((serde_json::json!({"skills":[]}), ExactFrontmatter::new()))
                })),
            ));
            let body = r#"{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"skillstore_search"}}"#;
            let good = "Authorization: Bearer local-fixture\r\n";
            assert_eq!(request(addr, "not-local.invalid", good, body).await.0, 403);
            assert_eq!(request(addr, &host, &format!("{good}Origin: http://localhost\r\n"), body).await.0, 403);
            let missing = request(addr, &host, "", body).await;
            assert_eq!(missing.0, 401);
            assert!(missing.1.contains("www-authenticate: bearer"));
            assert!(missing.2.is_empty());
            assert_eq!(request(addr, &host, &format!("{good}{good}"), body).await.0, 401);
            assert_eq!(checked.load(Ordering::SeqCst), 0);
            assert_eq!(request(addr, &host, "Authorization: Bearer wrong\r\n", body).await.0, 401);
            assert_eq!(dispatched.load(Ordering::SeqCst), 0);
            let accepted = request(addr, &host, good, body).await;
            assert_eq!(accepted.0, 200, "{accepted:?}");
            assert!(accepted.1.contains("cache-control: no-store"));
            let output: Value = serde_json::from_str(&accepted.2).unwrap();
            assert_eq!(output["result"]["content"][0]["text"], "[]");
            assert_eq!(dispatched.load(Ordering::SeqCst), 1);
            let init = r#"{"jsonrpc":"2.0","id":2,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"fixture","version":"1"}}}"#;
            let (status, headers, body) = request(addr, &host, good, init).await;
            assert_eq!(status, 200, "{body}");
            assert!(!headers.contains("mcp-session-id"));
            let legacy: Value = serde_json::from_str(&body).unwrap();
            assert_eq!(legacy["result"]["protocolVersion"], "2025-11-25");
            assert_eq!(legacy["result"]["capabilities"], serde_json::json!({"tools":{}}));
            let legacy_list = r#"{"jsonrpc":"2.0","id":3,"method":"skills/list"}"#;
            let (_, _, absent) = request(addr, &host, good, legacy_list).await;
            assert_eq!(serde_json::from_str::<Value>(&absent).unwrap()["error"]["code"], -32601);

            let modern = |method| serde_json::json!({"jsonrpc":"2.0","id":4,"method":method,
                "params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28",
                    "io.modelcontextprotocol/clientInfo":{"name":"fixture","version":"1"},
                    "io.modelcontextprotocol/clientCapabilities":{}}}}).to_string();
            let header = |method| format!("{good}Mcp-Protocol-Version: 2026-07-28\r\nMcp-Method: {method}\r\n");
            let (status, headers, discovery) = request(addr, &host, &header("server/discover"), &modern("server/discover")).await;
            assert_eq!(status, 200, "{discovery}");
            assert!(!headers.contains("mcp-session-id"));
            let capabilities = &serde_json::from_str::<Value>(&discovery).unwrap()["result"]["capabilities"];
            assert!(capabilities["extensions"]["io.modelcontextprotocol/skills"].is_object());
            let (status, _, list) = request(addr, &host, &header("skills/list"), &modern("skills/list")).await;
            assert_eq!(status, 200, "{list}");
            let list: Value = serde_json::from_str(&list).unwrap();
            assert_eq!(list["result"]["skills"], serde_json::json!([]));
            assert_eq!(list["result"]["ttlMs"], 0);
            assert_eq!(list["result"]["cacheScope"], "private");
            task.abort();
        });
    }
}
