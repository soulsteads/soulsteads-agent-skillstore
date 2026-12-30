//! Experimental local native service adapters. The Rust release does not
//! replace the supported Python service yet.

use crate::{
    access_tokens::BearerDigest,
    http_transport::{
        BrowserReply, BrowserRequest, HttpServer, RpcError, StaticAsset, BROWSER_SESSION_TTL,
    },
    registry::Registry,
};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    collections::VecDeque, error::Error, io, net::SocketAddr, path::Path, sync::Mutex,
    time::Instant,
};

const MAX_BROWSER_SESSIONS: usize = 1024;

struct SessionLease {
    cookie_digest: [u8; 32],
    selector: String,
    // Recheck the access table on each RPC without retaining the bearer or grants.
    bearer_digest: BearerDigest,
    expires: Instant,
}

#[derive(Default)]
struct BrowserSessions(Mutex<VecDeque<SessionLease>>);

fn http_error(status: u16, code: &str, message: &str) -> RpcError {
    RpcError {
        status,
        payload: json!({"ok":false, "error":code, "message":message}),
    }
}

fn internal_error() -> RpcError {
    http_error(500, "error", "internal server error")
}

fn session_ended() -> RpcError {
    RpcError {
        status: 401,
        payload: json!({"ok":false, "message":"Session ended. Connect again."}),
    }
}

impl From<crate::rpc_dispatch::RpcError> for RpcError {
    fn from(error: crate::rpc_dispatch::RpcError) -> Self {
        Self {
            status: error.status,
            payload: error.body,
        }
    }
}

impl BrowserSessions {
    fn handle(
        &self,
        root: &Path,
        location: &str,
        version: &str,
        request: BrowserRequest,
    ) -> Result<BrowserReply, RpcError> {
        match request {
            BrowserRequest::Connect { authorization } => {
                let bearer_digest = BearerDigest::from_header(&authorization)
                    .and_then(|digest| digest.lookup(root).map(|_| digest))
                    .map_err(|err| {
                        if err.kind() == io::ErrorKind::PermissionDenied {
                            http_error(403, "permission_denied", &err.to_string())
                        } else {
                            internal_error()
                        }
                    })?;
                let mut entropy = [0u8; 56];
                getrandom::fill(&mut entropy).map_err(|_| internal_error())?;
                let selector = URL_SAFE_NO_PAD.encode(&entropy[..24]);
                let cookie = URL_SAFE_NO_PAD.encode(&entropy[24..]);
                let cookie_digest = Sha256::digest(cookie.as_bytes()).into();
                let mut leases = self.0.lock().map_err(|_| internal_error())?;
                let now = Instant::now();
                leases.retain(|lease| lease.expires > now);
                if leases
                    .iter()
                    .any(|lease| lease.selector == selector || lease.cookie_digest == cookie_digest)
                {
                    return Err(internal_error());
                }
                if leases.len() >= MAX_BROWSER_SESSIONS {
                    leases.pop_front();
                }
                leases.push_back(SessionLease {
                    cookie_digest,
                    selector: selector.clone(),
                    bearer_digest,
                    expires: now + BROWSER_SESSION_TTL,
                });
                Ok(BrowserReply::Connected { selector, cookie })
            }
            BrowserRequest::Logout(session) => {
                if let Some(cookie) = session.cookie {
                    let digest: [u8; 32] = Sha256::digest(cookie.as_bytes()).into();
                    self.0
                        .lock()
                        .map_err(|_| internal_error())?
                        .retain(|lease| {
                            lease.selector != session.selector || lease.cookie_digest != digest
                        });
                }
                Ok(BrowserReply::LoggedOut {
                    selector: session.selector,
                })
            }
            BrowserRequest::Rpc {
                session,
                method,
                params,
            } => {
                let cookie = session.cookie.ok_or_else(session_ended)?;
                let digest: [u8; 32] = Sha256::digest(cookie.as_bytes()).into();
                let bearer_digest = {
                    let mut leases = self.0.lock().map_err(|_| internal_error())?;
                    let now = Instant::now();
                    leases.retain(|lease| lease.expires > now);
                    leases
                        .iter()
                        .find(|lease| {
                            lease.selector == session.selector && lease.cookie_digest == digest
                        })
                        .ok_or_else(session_ended)?
                        .bearer_digest
                        .clone()
                };
                let actor = bearer_digest.lookup(root).map_err(|error| {
                    if error.kind() == io::ErrorKind::PermissionDenied {
                        session_ended()
                    } else {
                        internal_error()
                    }
                })?;
                crate::rpc_dispatch::native_http_dispatch(
                    root,
                    location,
                    version,
                    Some(actor),
                    &method,
                    &params,
                )
                .map(BrowserReply::Rpc)
                .map_err(Into::into)
            }
        }
    }
}

fn asset(path: &str) -> Option<StaticAsset> {
    const CSP: &str = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'";
    let (bytes, content_type): (&[u8], &str) = match path {
        "/" => (include_bytes!("../web_assets/index.html"), "text/html"),
        "/ui/app.js" => (include_bytes!("../web_assets/app.js"), "text/javascript"),
        "/ui/library.js" => (
            include_bytes!("../web_assets/library.js"),
            "text/javascript",
        ),
        "/ui/agents.js" => (include_bytes!("../web_assets/agents.js"), "text/javascript"),
        "/ui/sync-issues.json" => (
            include_bytes!("../web_assets/sync-issues.json"),
            "application/json",
        ),
        "/ui/app.css" => (
            concat!(
                include_str!("../web_assets/platform-ui/theme.css"),
                "\n",
                include_str!("../web_assets/app.css"),
            )
            .as_bytes(),
            "text/css",
        ),
        "/ui/favicon.svg" => (include_bytes!("../web_assets/favicon.svg"), "image/svg+xml"),
        _ => return None,
    };
    Some(StaticAsset {
        bytes,
        content_type,
        csp: CSP,
    })
}

pub fn serve(
    root: impl AsRef<Path>,
    address: SocketAddr,
    private_read: bool,
) -> Result<(), Box<dyn Error>> {
    serve_with_web_ui(root, address, private_read, true)
}

/// Serve the unchanged registry API with optional browser pages and sessions.
pub fn serve_with_web_ui(
    root: impl AsRef<Path>,
    address: SocketAddr,
    private_read: bool,
    web_ui: bool,
) -> Result<(), Box<dyn Error>> {
    let root = root.as_ref().canonicalize()?;
    let location = root
        .to_str()
        .ok_or_else(|| io::Error::other("registry path is not UTF-8"))?
        .to_owned();
    let version = env!("CARGO_PKG_VERSION");
    let info = crate::recovery::open(&root)?.info(&location, version)?;
    crate::tracked_write::prepare_listener(&root)?;
    let store_id = info["store_id"]
        .as_str()
        .ok_or_else(|| io::Error::other("registry has no store id"))?
        .to_owned();
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()?;
    runtime.block_on(async move {
        let server = HttpServer::bind(address, store_id, version.to_owned(), private_read).await?;
        let server = if web_ui {
            let browser_root = root.clone();
            let browser_location = location.clone();
            let browser_sessions = BrowserSessions::default();
            server.with_assets(asset).with_browser(move |request| {
                browser_sessions.handle(&browser_root, &browser_location, version, request)
            })
        } else {
            server
        };
        // Port 0 is useful for a local transient test. Never print tokens or RPC arguments.
        eprintln!(
            "Skillstore Rust listening on http://{}",
            server.local_addr()?
        );
        server
            .serve(move |request| {
                crate::rpc_dispatch::native_http(&root, &location, version, private_read, request)
                    .map_err(Into::into)
            })
            .await
    })?;
    Ok(())
}

pub fn serve_mcp(
    root: impl AsRef<Path>,
    port: u16,
    enable_skills: bool,
) -> Result<(), Box<dyn Error>> {
    use crate::{
        mcp_http_rpc::{CallError, SkillsDispatcher},
        mcp_http_transport::{Authorizer, Dispatcher, McpHttpServer},
        registry::RegistryError,
    };
    use std::sync::Arc;
    let root = root.as_ref().canonicalize()?;
    crate::recovery::open(&root)?;
    let catalog_root = root.clone();
    let skills_root = root.clone();
    let skills: Option<Arc<SkillsDispatcher>> = enable_skills.then(|| {
        Arc::new(
            move |method: &str, params: &serde_json::Map<String, serde_json::Value>| {
                let registry = Registry::open(&skills_root).map_err(|_| CallError::Unavailable)?;
                crate::mcp_skills::call(&registry, method, params)
            },
        ) as Arc<SkillsDispatcher>
    });
    let authorize: Arc<Authorizer> = Arc::new(move |bearer| {
        crate::access_tokens::authenticate(&root, Some(&format!("Bearer {bearer}")))
            .is_ok_and(|actor| actor.is_some_and(|actor| actor.authenticated))
    });
    let catalog: Arc<Dispatcher> = Arc::new(move |tool, params| {
        let store = Registry::open(&catalog_root).map_err(|_| CallError::Unavailable)?;
        let arg = |key| params.get(key).and_then(serde_json::Value::as_str);
        let result = match tool {
            "skillstore_search" => store
                .list_skills(arg("query"), false)
                .map(|rows| serde_json::json!(rows)),
            "skillstore_inspect" => match (arg("name"), arg("version")) {
                (Some(name), Some(version)) => store.release(name, version),
                (Some(name), None) => store.latest_reviewed(name),
                _ => return Err(CallError::NotFound),
            },
            _ => return Err(CallError::NotFound),
        };
        match result {
            Ok(result) => Ok(result),
            Err(
                RegistryError::NotFound(_)
                | RegistryError::LookupNotFound(_)
                | RegistryError::InvalidVersion,
            ) => Err(CallError::NotFound),
            Err(RegistryError::NoReviewedRelease) => Err(CallError::NotReviewed),
            Err(_) => Err(CallError::Unavailable),
        }
    });
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()?;
    runtime.block_on(async move {
        let server = McpHttpServer::bind(port, env!("CARGO_PKG_VERSION").to_owned()).await?;
        eprintln!(
            "Skillstore Rust MCP listening on http://{}/mcp",
            server.local_addr()?
        );
        server.serve(authorize, catalog, skills).await
    })?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::http_transport::{BrowserSession, RpcRequest};
    use serde_json::Map;

    #[test]
    fn shared_theme_matches_reviewed_bundle_and_existing_asset_route() {
        let theme = include_bytes!("../web_assets/platform-ui/theme.css");
        let manifest = include_bytes!("../web_assets/platform-ui/components.json");
        assert_eq!(theme.len(), 2187);
        assert_eq!(
            format!("{:x}", Sha256::digest(theme)),
            "af8b5e40698882a58540adedb722cc47458eba242cff58399ebf232d59845e08"
        );
        assert_eq!(
            format!("{:x}", Sha256::digest(manifest)),
            "43f24a7bc11b045c7190e79f631cfcae7b6d33412ba76313a85409e7abcc630a"
        );
        let pin: serde_json::Value = serde_json::from_slice(manifest).unwrap();
        assert_eq!(
            pin["source_commit"],
            "cf856c40882b6c1ef34a207733b09c1fd5e8143b"
        );
        assert_eq!(pin["components"]["ui-theme"]["file"], "theme.css");
        assert_eq!(pin["components"]["ui-theme"]["bytes"], theme.len());
        let css = asset("/ui/app.css").expect("existing stylesheet route");
        assert_eq!(css.content_type, "text/css");
        assert_eq!(css.csp, asset("/").unwrap().csp);
        assert_eq!(
            css.bytes,
            [
                theme.as_slice(),
                b"\n",
                include_bytes!("../web_assets/app.css").as_slice()
            ]
            .concat()
        );
        assert!(asset("/ui/platform-ui/theme.css").is_none());
    }

    #[test]
    fn expired_browser_session_cannot_dispatch_with_a_live_bearer() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join("registry");
        let location = root.to_str().unwrap();
        let version = env!("CARGO_PKG_VERSION");
        let credential_file = dir.path().join("fixture-credential");
        crate::init::init(&root, &[], "fixture-owner", "human").unwrap();
        crate::access_tokens::mint_to_file(
            &root,
            "fixture-reader",
            "human",
            false,
            &crate::submission::timestamp(),
            &credential_file,
        )
        .unwrap();
        let credential = std::fs::read_to_string(&credential_file).unwrap();
        let authorization = format!("Bearer {}", credential.trim());
        let sessions = BrowserSessions::default();
        let Ok(BrowserReply::Connected { selector, cookie }) = sessions.handle(
            &root,
            location,
            version,
            BrowserRequest::Connect {
                authorization: authorization.clone(),
            },
        ) else {
            panic!("expected a session for the valid fixture bearer");
        };
        let rpc = || BrowserRequest::Rpc {
            session: BrowserSession {
                selector: selector.clone(),
                cookie: Some(cookie.clone()),
            },
            method: "info".to_owned(),
            params: Map::new(),
        };

        let deadline = sessions.0.lock().unwrap()[0].expires;
        assert!(matches!(
            sessions.handle(&root, location, version, rpc()),
            Ok(BrowserReply::Rpc(_))
        ));
        assert_eq!(
            sessions.0.lock().unwrap()[0].expires,
            deadline,
            "browser RPC must not extend the lease"
        );
        sessions.0.lock().unwrap()[0].expires = Instant::now();
        assert!(matches!(
            sessions.handle(&root, location, version, rpc()),
            Err(RpcError { status: 401, .. })
        ));
        assert!(sessions.0.lock().unwrap().is_empty());
        assert!(crate::rpc_dispatch::native_http(
            &root,
            location,
            version,
            true,
            RpcRequest {
                method: "info".to_owned(),
                params: Map::new(),
                authorization: Some(authorization),
            }
        )
        .is_ok());
    }
}
