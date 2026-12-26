//! Bounded HTTP/1 transport for Skillstore JSON RPC.
//! Keep plain HTTP local, or explicitly require authenticated reads when
//! a private container network or trusted TLS proxy needs a non-loopback bind.
//!
//! Dispatch, authorization and registry changes are outside the transport.
//! No request payloads, credentials or parser errors are logged here.

use http_body_util::{BodyExt, Full, Limited};
use hyper::{
    body::{Bytes, Incoming},
    header::{
        HeaderValue, AUTHORIZATION, CACHE_CONTROL, CONTENT_LENGTH, CONTENT_TYPE, COOKIE,
        SET_COOKIE, TRANSFER_ENCODING,
    },
    server::conn::http1,
    service::service_fn,
    HeaderMap, Method, Request, Response, StatusCode,
};
use hyper_util::rt::{TokioIo, TokioTimer};
use serde_json::{json, Map, Value};
use std::{convert::Infallible, io, net::SocketAddr, sync::Arc, time::Duration};
use tokio::{net::TcpListener, sync::Semaphore};

pub const MAX_BODY: usize = 40 * 1024 * 1024;
const MAX_CONNECTIONS: usize = 8;
const HEADER_TIMEOUT: Duration = Duration::from_secs(10);
const BODY_TIMEOUT: Duration = Duration::from_secs(15);
const MAX_HEADER_BYTES: usize = 32 * 1024;
const CONNECTION_TIMEOUT: Duration = Duration::from_secs(60);
const BROWSER_PATH: &str = "/v1/browser/";
const COOKIE_PREFIX: &str = "skillstore_session_";
const SESSION_HEADER: &str = "x-skillstore-session";
pub(crate) const BROWSER_SESSION_TTL: Duration = Duration::from_secs(8 * 60 * 60);

pub struct RpcRequest {
    pub method: String,
    pub params: Map<String, Value>,
    /// Raw Authorization value, not a parsed or validated credential.
    pub authorization: Option<String>,
}

pub struct RpcError {
    pub status: u16,
    pub payload: Value,
}

pub(crate) struct BrowserSession {
    pub selector: String,
    pub cookie: Option<String>,
}

pub(crate) enum BrowserRequest {
    Connect {
        authorization: String,
    },
    Rpc {
        session: BrowserSession,
        method: String,
        params: Map<String, Value>,
    },
    Logout(BrowserSession),
}

pub(crate) enum BrowserReply {
    Connected { selector: String, cookie: String },
    Rpc(Value),
    LoggedOut { selector: String },
}

type BrowserHandler = dyn Fn(BrowserRequest) -> Result<BrowserReply, RpcError> + Send + Sync;

#[derive(Clone, Copy)]
pub struct StaticAsset {
    pub bytes: &'static [u8],
    /// MIME type without charset, as in Python's asset table.
    pub content_type: &'static str,
    pub csp: &'static str,
}

pub struct HttpServer {
    loopback_only: bool,
    listener: TcpListener,
    health: Arc<Value>,
    assets: Option<fn(&str) -> Option<StaticAsset>>,
    browser: Option<Arc<BrowserHandler>>,
}

impl HttpServer {
    pub async fn bind(
        address: SocketAddr,
        store_id: String,
        version: String,
        private_reads: bool,
    ) -> io::Result<Self> {
        let loopback_only = address.ip().is_loopback();
        if !loopback_only && !private_reads {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "non-loopback Skillstore HTTP requires --private-read",
            ));
        }
        Ok(Self {
            loopback_only,
            listener: TcpListener::bind(address).await?,
            health: Arc::new(
                json!({"ok":true,"service":"skillstore","version":version,"store_id":store_id}),
            ),
            assets: None,
            browser: None,
        })
    }

    pub fn local_addr(&self) -> io::Result<SocketAddr> {
        self.listener.local_addr()
    }

    pub fn with_assets(mut self, assets: fn(&str) -> Option<StaticAsset>) -> Self {
        self.assets = Some(assets);
        self
    }

    pub(crate) fn with_browser(
        mut self,
        handler: impl Fn(BrowserRequest) -> Result<BrowserReply, RpcError> + Send + Sync + 'static,
    ) -> Self {
        self.browser = Some(Arc::new(handler));
        self
    }

    pub async fn serve<H>(self, handler: H) -> io::Result<()>
    where
        H: Fn(RpcRequest) -> Result<Value, RpcError> + Send + Sync + 'static,
    {
        let handler = Arc::new(handler);
        let permits = Arc::new(Semaphore::new(MAX_CONNECTIONS));
        let dispatch_slots = Arc::new(Semaphore::new(MAX_CONNECTIONS));
        loop {
            let permit = permits
                .clone()
                .acquire_owned()
                .await
                .expect("server owns semaphore");
            let (stream, peer) = self.listener.accept().await?;
            if self.loopback_only && !peer.ip().is_loopback() {
                continue;
            }
            let handler = handler.clone();
            let health = self.health.clone();
            let assets = self.assets;
            let browser = self.browser.clone();
            let dispatch_slots = dispatch_slots.clone();
            tokio::spawn(async move {
                let service = service_fn(move |request| {
                    respond(
                        request,
                        handler.clone(),
                        health.clone(),
                        assets,
                        browser.clone(),
                        dispatch_slots.clone(),
                    )
                });
                let mut builder = http1::Builder::new();
                builder
                    .keep_alive(false)
                    .max_headers(64)
                    .max_buf_size(MAX_HEADER_BYTES)
                    .timer(TokioTimer::new())
                    .header_read_timeout(HEADER_TIMEOUT);
                let _ = tokio::time::timeout(
                    CONNECTION_TIMEOUT,
                    builder.serve_connection(TokioIo::new(stream), service),
                )
                .await;
                drop(permit);
            });
        }
    }
}

type Reply = Response<Full<Bytes>>;

fn reply(status: StatusCode, body: &Value) -> Reply {
    let bytes = serde_json::to_vec(body).expect("JSON value is serializable");
    Response::builder()
        .status(status)
        .header(CONTENT_TYPE, "application/json")
        .header(CACHE_CONTROL, "no-store")
        .body(Full::new(Bytes::from(bytes)))
        .expect("constant response headers are valid")
}

fn error(status: StatusCode, code: &str, message: &str) -> Reply {
    reply(status, &json!({"ok":false,"error":code,"message":message}))
}

fn body_length_error() -> Reply {
    error(
        StatusCode::BAD_REQUEST,
        "usage_error",
        "request body missing or too large",
    )
}

fn body_syntax_error() -> Reply {
    error(
        StatusCode::BAD_REQUEST,
        "usage_error",
        r#"body must be JSON: {"method": "...", "params": {...}}"#,
    )
}

fn internal_error() -> Reply {
    error(
        StatusCode::INTERNAL_SERVER_ERROR,
        "error",
        "internal server error",
    )
}

fn asset_reply(asset: StaticAsset) -> Reply {
    let content_type = format!("{}; charset=utf-8", asset.content_type);
    let (Ok(content_type), Ok(csp)) = (
        HeaderValue::from_str(&content_type),
        HeaderValue::from_str(asset.csp),
    ) else {
        return internal_error();
    };
    Response::builder()
        .status(StatusCode::OK)
        .header(CONTENT_TYPE, content_type)
        .header(CACHE_CONTROL, "no-store")
        .header("referrer-policy", "no-referrer")
        .header("x-content-type-options", "nosniff")
        .header("content-security-policy", csp)
        .body(Full::new(Bytes::from_static(asset.bytes)))
        .expect("response headers are valid")
}

fn envelope(body: &[u8]) -> Option<(String, Map<String, Value>)> {
    let value: Value = serde_json::from_slice(body).ok()?;
    let mut value = match value {
        Value::Object(value) => value,
        _ => return None,
    };
    let method = match value.remove("method")? {
        Value::String(method) => method,
        _ => return None,
    };
    let params = match value.remove("params") {
        Some(Value::Object(params)) => params,
        None | Some(Value::Null | Value::Bool(false)) => Map::new(),
        Some(Value::Number(n)) if n.as_f64() == Some(0.0) => Map::new(),
        Some(Value::String(s)) if s.is_empty() => Map::new(),
        Some(Value::Array(items)) if items.is_empty() => Map::new(),
        _ => return None,
    };
    Some((method, params))
}

async fn respond<H>(
    request: Request<Incoming>,
    handler: Arc<H>,
    health: Arc<Value>,
    assets: Option<fn(&str) -> Option<StaticAsset>>,
    browser: Option<Arc<BrowserHandler>>,
    dispatch_slots: Arc<Semaphore>,
) -> Result<Reply, Infallible>
where
    H: Fn(RpcRequest) -> Result<Value, RpcError> + Send + Sync + 'static,
{
    let path = request
        .uri()
        .path_and_query()
        .map_or("", |value| value.as_str());
    if request.method() == Method::GET {
        if let Some(asset) = assets.and_then(|lookup| lookup(path)) {
            return Ok(asset_reply(asset));
        }
        if path == "/v1/health" {
            return Ok(reply(StatusCode::OK, &health));
        }
        return Ok(error(
            StatusCode::NOT_FOUND,
            "not_found",
            "use POST /v1/rpc",
        ));
    }
    if request.method() != Method::POST {
        return Ok(error(
            StatusCode::NOT_IMPLEMENTED,
            "error",
            "unsupported HTTP method",
        ));
    }
    if let Some(browser) = browser {
        if request.uri().authority().is_none() {
            if let Some(action) = BrowserAction::from_path(path) {
                return Ok(respond_browser(request, action, browser, dispatch_slots).await);
            }
        }
    }
    if path != "/v1/rpc" {
        return Ok(error(
            StatusCode::NOT_FOUND,
            "not_found",
            "use POST /v1/rpc",
        ));
    }

    let auth = request.headers().get(AUTHORIZATION).map(header_text);
    let (method, params) = match read_rpc(request).await {
        Ok(envelope) => envelope,
        Err(response) => return Ok(response),
    };
    Ok(run_dispatch(
        dispatch_slots,
        move || {
            handler(RpcRequest {
                method,
                params,
                authorization: auth,
            })
        },
        rpc_reply,
    )
    .await)
}

fn header_text(value: &HeaderValue) -> String {
    // Preserve header presence even for non-ASCII input; never turn an
    // unsupported value into an unauthenticated request.
    value.as_bytes().iter().copied().map(char::from).collect()
}

async fn read_rpc(request: Request<Incoming>) -> Result<(String, Map<String, Value>), Reply> {
    let mut lengths = request.headers().get_all(CONTENT_LENGTH).iter();
    let length = lengths
        .next()
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<usize>().ok());
    let Some(length) = length.filter(|length| *length > 0 && *length <= MAX_BODY) else {
        return Err(body_length_error());
    };
    if lengths.next().is_some() || request.headers().contains_key(TRANSFER_ENCODING) {
        return Err(body_length_error());
    }
    let body = match tokio::time::timeout(
        BODY_TIMEOUT,
        Limited::new(request.into_body(), MAX_BODY).collect(),
    )
    .await
    {
        Ok(Ok(body)) => body.to_bytes(),
        Ok(Err(_)) => return Err(body_syntax_error()),
        Err(_) => {
            return Err(error(
                StatusCode::REQUEST_TIMEOUT,
                "usage_error",
                "request body timed out",
            ))
        }
    };
    if body.len() != length {
        return Err(body_syntax_error());
    }
    envelope(&body).ok_or_else(body_syntax_error)
}

fn rpc_reply(result: Value) -> Reply {
    reply(StatusCode::OK, &json!({"ok":true,"result":result}))
}

async fn run_dispatch<T: Send + 'static>(
    dispatch_slots: Arc<Semaphore>,
    dispatch: impl FnOnce() -> Result<T, RpcError> + Send + 'static,
    success: impl FnOnce(T) -> Reply,
) -> Reply {
    // A connection may time out while the caller's blocking work continues.
    // Hold this separate slot until the caller actually returns.
    let permit = dispatch_slots
        .acquire_owned()
        .await
        .expect("server owns dispatcher semaphore");
    let result = tokio::task::spawn_blocking(move || {
        let _permit = permit;
        dispatch()
    })
    .await;
    match result {
        Ok(Ok(result)) => success(result),
        Ok(Err(error)) => match StatusCode::from_u16(error.status) {
            Ok(status) if status.is_client_error() || status.is_server_error() => {
                reply(status, &error.payload)
            }
            _ => internal_error(),
        },
        Err(_) => internal_error(),
    }
}

#[derive(Clone, Copy)]
enum BrowserAction {
    Connect,
    Rpc,
    Logout,
}

impl BrowserAction {
    fn from_path(path: &str) -> Option<Self> {
        match path.strip_prefix(BROWSER_PATH)? {
            "session" => Some(Self::Connect),
            "rpc" => Some(Self::Rpc),
            "logout" => Some(Self::Logout),
            _ => None,
        }
    }
}

fn single_header<'a>(headers: &'a HeaderMap, name: &'static str) -> Result<Option<&'a str>, ()> {
    let mut values = headers.get_all(name).iter();
    let value = values
        .next()
        .map(|value| value.to_str())
        .transpose()
        .map_err(|_| ())?;
    if values.next().is_some() {
        return Err(());
    }
    Ok(value)
}

fn browser_value(value: &str, len: usize) -> bool {
    value.len() == len
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

fn session_cookie(headers: &HeaderMap, selector: &str) -> Option<String> {
    let name = format!("{COOKIE_PREFIX}{selector}");
    let mut cookie = None;
    for header in headers.get_all(COOKIE) {
        for pair in header.to_str().ok()?.split(';') {
            if let Some((key, value)) = pair.trim().split_once('=') {
                if key == name {
                    if cookie.is_some() || !browser_value(value, 43) {
                        return None;
                    }
                    cookie = Some(value);
                }
            }
        }
    }
    cookie.map(str::to_owned)
}

fn browser_forbidden(message: &str) -> Reply {
    error(StatusCode::FORBIDDEN, "permission_denied", message)
}

async fn respond_browser(
    request: Request<Incoming>,
    action: BrowserAction,
    handler: Arc<BrowserHandler>,
    dispatch_slots: Arc<Semaphore>,
) -> Reply {
    let headers = request.headers();
    // A browser cannot attach this non-simple header cross-origin because this
    // service does not grant CORS access. Check Fetch Metadata when present.
    let Ok(Some(selector)) = single_header(headers, SESSION_HEADER) else {
        return browser_forbidden("this action requires a same-origin browser request");
    };
    if selector.is_empty()
        || !matches!(
            single_header(headers, "sec-fetch-site"),
            Ok(None | Some("same-origin"))
        )
    {
        return browser_forbidden("this action requires a same-origin browser request");
    }
    let work = if matches!(action, BrowserAction::Connect) {
        match single_header(headers, AUTHORIZATION.as_str()) {
            Ok(Some(auth)) if selector == "connect" && !auth.is_empty() => {
                BrowserRequest::Connect {
                    authorization: auth.to_owned(),
                }
            }
            _ => return browser_forbidden("an access token is required to connect"),
        }
    } else {
        if !browser_value(selector, 32) {
            return browser_forbidden("invalid browser session selector");
        }
        let session = BrowserSession {
            selector: selector.to_owned(),
            cookie: session_cookie(headers, selector),
        };
        if matches!(action, BrowserAction::Rpc) {
            // Neither session expiry nor token/grant authority is checked until
            // the complete bounded RPC body has been received and parsed.
            let (method, params) = match read_rpc(request).await {
                Ok(envelope) => envelope,
                Err(response) => return response,
            };
            BrowserRequest::Rpc {
                session,
                method,
                params,
            }
        } else {
            BrowserRequest::Logout(session)
        }
    };
    run_dispatch(dispatch_slots, move || handler(work), browser_reply).await
}

fn browser_reply(result: BrowserReply) -> Reply {
    let (selector, cookie, age, body) = match result {
        BrowserReply::Connected { selector, cookie } => {
            let body = json!({"ok": true, "selector": selector});
            (selector, cookie, BROWSER_SESSION_TTL.as_secs(), body)
        }
        BrowserReply::LoggedOut { selector } => (selector, String::new(), 0, json!({"ok":true})),
        BrowserReply::Rpc(result) => return rpc_reply(result),
    };
    let cookie = format!(
        "{COOKIE_PREFIX}{selector}={cookie}; Path={BROWSER_PATH}; Secure; HttpOnly; SameSite=Strict; Max-Age={age}"
    );
    let Ok(cookie) = HeaderValue::from_str(&cookie) else {
        return internal_error();
    };
    let mut response = reply(StatusCode::OK, &body);
    response.headers_mut().insert(SET_COOKIE, cookie);
    response
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::{
        io::{AsyncReadExt, AsyncWriteExt},
        net::TcpStream,
        runtime::Builder,
    };

    async fn raw(addr: SocketAddr, method: &str, path: &str, body: &[u8]) -> (u16, String, Value) {
        let mut stream = TcpStream::connect(addr).await.unwrap();
        stream.write_all(format!("{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nAuthorization: Bearer fixture-only\r\nContent-Length: {}\r\n\r\n", body.len()).as_bytes()).await.unwrap();
        stream.write_all(body).await.unwrap();
        let mut response = String::new();
        stream.read_to_string(&mut response).await.unwrap();
        let (head, body) = response.split_once("\r\n\r\n").unwrap();
        let status = head.split_whitespace().nth(1).unwrap().parse().unwrap();
        (
            status,
            head.to_ascii_lowercase(),
            serde_json::from_str(body).unwrap(),
        )
    }

    #[test]
    fn real_loopback_routes_match_python_oracle() {
        Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
            assert!(HttpServer::bind("0.0.0.0:0".parse().unwrap(), "fixture".into(), "0.2.0".into(), false).await.is_err());
            let http = HttpServer::bind("127.0.0.1:0".parse().unwrap(), "fixture".into(), "0.2.0".into(), false).await.unwrap();
            let addr = http.local_addr().unwrap();
            let task = tokio::spawn(http.serve(|request| {
                assert_eq!(request.authorization.as_deref(), Some("Bearer fixture-only"));
                assert_eq!(request.method, "info");
                assert!(request.params.is_empty());
                Ok(json!({"store_id":"fixture"}))
            }));
            let scenarios: [(&str, &str, &[u8]); 7] = [
                ("GET", "/v1/health", b""), ("GET", "/v1/missing", b""),
                ("POST", "/v1/rpc", b""), ("POST", "/v1/rpc", b"{"),
                ("POST", "/v1/rpc", br#"{"method":"info","params":false}"#),
                ("POST", "/v1/rpc", br#"{"method":"info","params":[]}"#),
                ("POST", "/v1/rpc", br#"{"method":"info","params":["x"]}"#),
            ];
            let oracle: Vec<(u16, String, Value)> = serde_json::from_str(r##"[[200,"no-store",{"ok":true,"service":"skillstore","version":"0.2.0","store_id":"fixture"}],[404,"no-store",{"ok":false,"error":"not_found","message":"use POST /v1/rpc"}],[400,"no-store",{"ok":false,"error":"usage_error","message":"request body missing or too large"}],[400,"no-store",{"ok":false,"error":"usage_error","message":"body must be JSON: {\"method\": \"...\", \"params\": {...}}"}],[200,"no-store",{"ok":true,"result":{"store_id":"fixture"}}],[200,"no-store",{"ok":true,"result":{"store_id":"fixture"}}],[400,"no-store",{"ok":false,"error":"usage_error","message":"body must be JSON: {\"method\": \"...\", \"params\": {...}}"}]]"##).unwrap();
            for ((method, path, body), (expected_status, cache, expected_body)) in scenarios.into_iter().zip(oracle) {
                let (status, head, body) = raw(addr, method, path, body).await;
                assert_eq!(status, expected_status);
                assert!(head.contains(&format!("cache-control: {cache}")));
                assert_eq!(body, expected_body);
            }
            task.abort();
        });
    }
}
