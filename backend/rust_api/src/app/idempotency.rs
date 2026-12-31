use std::collections::HashSet;
use std::sync::OnceLock;

use axum::body::{to_bytes, Body};
use axum::extract::{MatchedPath, Request, State};
use axum::http::{header, HeaderValue, StatusCode};
use axum::middleware::Next;
use axum::response::{IntoResponse, Response};
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::db::{IdempotencyClaim, IdempotencyScope, StoredIdempotentResponse};
use crate::error::AppError;
use crate::models::api::{
    build_job_actions, build_job_links_with_workflow, ApiResponse, JobSubmissionView,
};
use crate::routes::common::request_base_url;
use crate::AppState;

/// Request extension injected by `idempotency::guard` so job-creation routes
/// can immediately record the reserved `job_id` on the in-flight idempotency
/// row before response serialization.
#[derive(Clone)]
pub struct IdempotencyLink {
    db: std::sync::Arc<crate::db::Db>,
    scope: OwnedScope,
}

impl IdempotencyLink {
    pub fn record_job_id(&self, job_id: &str) {
        if job_id.trim().is_empty() {
            return;
        }
        if let Err(error) = self
            .db
            .link_idempotency_job(self.scope.as_borrowed(), job_id)
        {
            tracing::warn!("could not link job_id {job_id} to idempotency key: {error:#}");
        }
    }
}

const RETENTION: chrono::Duration = chrono::Duration::hours(24);
const MAX_KEY_LENGTH: usize = 255;
const REQUEST_BODY_LIMIT: usize = 16 * 1024 * 1024;
const RESPONSE_BODY_LIMIT: usize = 8 * 1024 * 1024;

fn idempotent_routes() -> &'static HashSet<&'static str> {
    static ROUTES: OnceLock<HashSet<&'static str>> = OnceLock::new();
    ROUTES.get_or_init(|| {
        HashSet::from([
            "/api/v1/jobs",
            "/api/v1/jobs/:job_id/rerun",
            "/api/v1/jobs/:job_id/resume",
            "/api/v1/jobs/:job_id/retry-stage",
        ])
    })
}

pub async fn guard(
    State(state): State<AppState>,
    matched: Option<MatchedPath>,
    request: Request,
    next: Next,
) -> Response {
    if request.method() != axum::http::Method::POST {
        return next.run(request).await;
    }
    let Some(template) = matched.as_ref().map(MatchedPath::as_str) else {
        return next.run(request).await;
    };
    if !idempotent_routes().contains(template) {
        return next.run(request).await;
    }
    let key = match request.headers().get("idempotency-key") {
        None => return next.run(request).await,
        Some(value) => match parse_key(value) {
            Ok(key) => key,
            Err(error) => return error.into_response(),
        },
    };

    let method = request.method().as_str().to_string();
    let path = request
        .uri()
        .path_and_query()
        .map(|value| value.as_str().to_string())
        .unwrap_or_else(|| request.uri().path().to_string());
    let route = format!("{method} {template}");
    let owner = request
        .headers()
        .get("x-api-key")
        .and_then(|value| value.to_str().ok())
        .map(|value| sha256_hex(value.as_bytes()))
        .unwrap_or_else(|| "local".to_string());
    let scope_hash = sha256_hex(format!("{method}\0{template}\0{path}").as_bytes());

    let (parts, body) = request.into_parts();
    let body = match to_bytes(body, REQUEST_BODY_LIMIT).await {
        Ok(body) => body,
        Err(_) => {
            return AppError::bad_request("request body exceeds the idempotency limit")
                .into_response()
        }
    };
    let payload_hash = sha256_hex(&canonical_payload(&body));
    let request = Request::from_parts(parts, Body::from(body));
    let scope = OwnedScope {
        owner_user_id: owner,
        route,
        key,
        request_scope_sha256: scope_hash,
    };

    let db = state.db.clone();
    let claim_scope = scope.clone();
    let claim = tokio::task::spawn_blocking(move || {
        db.claim_idempotency_key(
            claim_scope.as_borrowed(),
            &payload_hash,
            chrono::Utc::now(),
            RETENTION,
        )
    })
    .await;
    match claim {
        Ok(Ok(IdempotencyClaim::Completed(stored))) => replay(stored),
        Ok(Ok(IdempotencyClaim::RecoveredJob(job_id))) => {
            recover_or_run(state, scope, request, next, job_id).await
        }
        Ok(Ok(IdempotencyClaim::InFlight)) => AppError::conflict_because(
            "idempotency_key_in_flight",
            "a request with this Idempotency-Key is still being processed",
        )
        .into_response(),
        Ok(Ok(IdempotencyClaim::Mismatch)) => AppError::conflict_because(
            "idempotency_key_reused",
            "this Idempotency-Key was already used with a different request",
        )
        .into_response(),
        Ok(Ok(IdempotencyClaim::Claimed)) => {
            let mut request = request;
            request.extensions_mut().insert(IdempotencyLink {
                db: state.db.clone(),
                scope: scope.clone(),
            });
            run_and_record(state, scope, request, next).await
        }
        Ok(Err(error)) => {
            tracing::error!("idempotency claim failed: {error:#}");
            AppError::internal("idempotency key lookup failed").into_response()
        }
        Err(error) => {
            tracing::error!("idempotency claim task failed: {error}");
            AppError::internal("idempotency key lookup failed").into_response()
        }
    }
}

fn parse_key(value: &HeaderValue) -> Result<String, AppError> {
    let raw = value
        .to_str()
        .map_err(|_| AppError::bad_request("Idempotency-Key must be visible ASCII"))?
        .trim();
    let key = raw
        .strip_prefix('"')
        .and_then(|value| value.strip_suffix('"'))
        .unwrap_or(raw);
    if key.is_empty()
        || key.len() > MAX_KEY_LENGTH
        || !key.bytes().all(|value| (0x21..=0x7e).contains(&value))
    {
        return Err(AppError::bad_request(format!(
            "Idempotency-Key must contain 1-{MAX_KEY_LENGTH} visible ASCII characters"
        )));
    }
    Ok(key.to_string())
}

fn canonical_payload(body: &[u8]) -> Vec<u8> {
    if body.is_empty() {
        return b"{}".to_vec();
    }
    let Ok(value) = serde_json::from_slice::<Value>(body) else {
        return body.to_vec();
    };
    serde_json::to_vec(&canonicalize(value)).unwrap_or_else(|_| body.to_vec())
}

fn canonicalize(value: Value) -> Value {
    match value {
        Value::Array(values) => Value::Array(values.into_iter().map(canonicalize).collect()),
        Value::Object(values) => {
            let mut entries: Vec<_> = values.into_iter().collect();
            entries.sort_by(|left, right| left.0.cmp(&right.0));
            let mut object = serde_json::Map::new();
            for (key, value) in entries {
                object.insert(key, canonicalize(value));
            }
            Value::Object(object)
        }
        value => value,
    }
}

fn sha256_hex(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    let mut output = String::with_capacity(digest.len() * 2);
    for byte in digest {
        use std::fmt::Write;
        let _ = write!(output, "{byte:02x}");
    }
    output
}

async fn run_and_record(
    state: AppState,
    scope: OwnedScope,
    request: Request,
    next: Next,
) -> Response {
    // Running the handler in a detached task lets it persist the response even if
    // the client disconnects before the request future completes.
    let db = state.db.clone();
    let task = tokio::spawn(async move {
        let response = match tokio::spawn(next.run(request)).await {
            Ok(response) => response,
            Err(error) => {
                tracing::error!("idempotent request handler failed: {error}");
                release_key(&db, &scope).await;
                return AppError::internal("request handler failed").into_response();
            }
        };
        if !response.status().is_success() {
            release_key(&db, &scope).await;
            return response;
        }
        let (parts, body) = response.into_parts();
        let bytes = match to_bytes(body, RESPONSE_BODY_LIMIT).await {
            Ok(bytes) => bytes,
            Err(error) => {
                tracing::warn!("could not buffer idempotent response: {error}");
                release_key(&db, &scope).await;
                return AppError::internal("could not store idempotent response").into_response();
            }
        };
        let stored = StoredIdempotentResponse {
            status: parts.status.as_u16(),
            content_type: parts
                .headers
                .get(header::CONTENT_TYPE)
                .and_then(|value| value.to_str().ok())
                .map(str::to_string),
            body: bytes.to_vec(),
        };
        let db_copy = db.clone();
        let complete_scope = scope.clone();
        match tokio::task::spawn_blocking(move || {
            db_copy.complete_idempotency_key(
                complete_scope.as_borrowed(),
                &stored,
                chrono::Utc::now(),
            )
        })
        .await
        {
            Ok(Ok(_)) => {}
            Ok(Err(error)) => tracing::warn!("could not store idempotent response: {error:#}"),
            Err(error) => tracing::warn!("idempotent response storage task failed: {error}"),
        }
        Response::from_parts(parts, Body::from(bytes))
    });
    match task.await {
        Ok(response) => response,
        Err(error) => {
            tracing::error!("idempotent request task failed: {error}");
            AppError::internal("request handler failed").into_response()
        }
    }
}

#[derive(Clone)]
struct OwnedScope {
    owner_user_id: String,
    route: String,
    key: String,
    request_scope_sha256: String,
}

impl OwnedScope {
    fn as_borrowed(&self) -> IdempotencyScope<'_> {
        IdempotencyScope {
            owner_user_id: &self.owner_user_id,
            route: &self.route,
            key: &self.key,
            request_scope_sha256: &self.request_scope_sha256,
        }
    }
}

async fn release_key(db: &std::sync::Arc<crate::db::Db>, scope: &OwnedScope) {
    let db = db.clone();
    let scope = scope.clone();
    match tokio::task::spawn_blocking(move || db.release_idempotency_key(scope.as_borrowed())).await
    {
        Ok(Ok(())) => {}
        Ok(Err(error)) => tracing::warn!("could not release idempotency key: {error:#}"),
        Err(error) => tracing::warn!("idempotency key release task failed: {error}"),
    }
}

async fn recover_or_run(
    state: AppState,
    scope: OwnedScope,
    mut request: Request,
    next: Next,
    job_id: String,
) -> Response {
    let base_url = request_base_url(request.headers(), state.config.port);
    let db = state.db.clone();
    let job_id_lookup = job_id.clone();
    let job_lookup = tokio::task::spawn_blocking(move || db.get_job(&job_id_lookup)).await;
    match job_lookup {
        Ok(Ok(job)) => {
            let view = JobSubmissionView {
                job_id: job.job_id.clone(),
                status: job.status.clone(),
                workflow: job.workflow.clone(),
                links: build_job_links_with_workflow(&job.job_id, &job.workflow, &base_url),
                actions: build_job_actions(&job, &base_url, false, false, false),
            };
            let body = serde_json::to_vec(&ApiResponse::ok(view)).unwrap_or_default();
            let stored = StoredIdempotentResponse {
                status: StatusCode::OK.as_u16(),
                content_type: Some("application/json".to_string()),
                body,
            };
            let db_complete = state.db.clone();
            let scope_complete = scope.clone();
            let stored_copy = stored.clone();
            let _ = tokio::task::spawn_blocking(move || {
                db_complete.complete_idempotency_key(
                    scope_complete.as_borrowed(),
                    &stored_copy,
                    chrono::Utc::now(),
                )
            })
            .await;
            replay(stored)
        }
        _ => {
            // Linked job no longer exists; release stale processing entry and run fresh.
            release_key(&state.db, &scope).await;
            request.extensions_mut().insert(IdempotencyLink {
                db: state.db.clone(),
                scope: scope.clone(),
            });
            run_and_record(state, scope, request, next).await
        }
    }
}

fn replay(stored: StoredIdempotentResponse) -> Response {
    let mut response = Response::new(Body::from(stored.body));
    *response.status_mut() = StatusCode::from_u16(stored.status).unwrap_or(StatusCode::OK);
    if let Some(content_type) = stored
        .content_type
        .as_deref()
        .and_then(|value| HeaderValue::from_str(value).ok())
    {
        response
            .headers_mut()
            .insert(header::CONTENT_TYPE, content_type);
    }
    response
        .headers_mut()
        .insert("idempotent-replayed", HeaderValue::from_static("true"));
    response
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn canonical_json_ignores_object_key_order() {
        assert_eq!(
            canonical_payload(br#"{"z":1,"a":{"y":2,"b":3}}"#),
            canonical_payload(br#"{"a":{"b":3,"y":2},"z":1}"#)
        );
    }

    #[test]
    fn idempotency_key_validation_accepts_quotes_and_rejects_bad_values() {
        assert_eq!(
            parse_key(&HeaderValue::from_static("\"key-1\"")).unwrap(),
            "key-1"
        );
        assert!(parse_key(&HeaderValue::from_static("bad key")).is_err());
        assert!(parse_key(&HeaderValue::from_static("")).is_err());
        let too_long = HeaderValue::from_str(&"k".repeat(256)).unwrap();
        assert!(parse_key(&too_long).is_err());
    }
}
