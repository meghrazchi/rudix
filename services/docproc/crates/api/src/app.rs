//! Routing and the request pipeline:
//! token -> single-use nonce -> body size -> body validation -> scope -> job slot -> executor
//! (timeout, panic isolation) -> result manifest.

use std::fmt;
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use axum::body::{to_bytes, Body};
use axum::extract::State;
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use docproc_core::token::{authorize, verify, TokenError, TokenPolicy};
use docproc_core::{ErrorCode, JobRequest, Limits, Operation};
use docproc_storage::{ObjectStore, ScopedStore};
use docproc_telemetry::Metrics;
use serde_json::{json, Value};

use crate::error::ApiError;
use crate::executor::{Executor, JobContext};
use crate::limiter::JobLimiter;
use crate::replay::{NonceCache, ReplayError};

/// Current Unix time in seconds; injectable for tests.
pub type Clock = Arc<dyn Fn() -> u64 + Send + Sync>;

/// The system clock.
pub fn system_clock() -> Clock {
    Arc::new(|| {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|elapsed| elapsed.as_secs())
            .unwrap_or(0)
    })
}

/// Shared state of the API.
#[derive(Clone)]
pub struct AppState {
    /// Accepted signing secrets (current first).
    pub secrets: Arc<Vec<Vec<u8>>>,
    /// Longest token lifetime, seconds.
    pub token_max_ttl_seconds: u64,
    /// Allowed clock skew, seconds.
    pub token_clock_skew_seconds: u64,
    /// Nonces of the accepted, unexpired tokens (single use, R15-07).
    pub nonces: Arc<NonceCache>,
    /// Resource limits.
    pub limits: Limits,
    /// Unscoped storage; jobs only see a [`ScopedStore`].
    pub store: Arc<dyn ObjectStore>,
    /// Runs the operations.
    pub executor: Arc<dyn Executor>,
    /// Job slots.
    pub limiter: Arc<JobLimiter>,
    /// Metrics.
    pub metrics: Metrics,
    /// Budget of the `/ready` storage check.
    pub ready_timeout: Duration,
    /// Time source.
    pub clock: Clock,
}

impl fmt::Debug for AppState {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("AppState")
            .field("secrets", &format!("<{} redacted>", self.secrets.len()))
            .field("limits", &self.limits)
            .field("store", &self.store)
            .field("executor", &self.executor)
            .finish_non_exhaustive()
    }
}

/// The API router: `/health`, `/ready`, and `POST /v1/<operation>`.
pub fn router(state: AppState) -> Router {
    let mut router = Router::new()
        .route("/health", get(health))
        .route("/ready", get(ready));
    for operation in Operation::ALL {
        router = router.route(
            operation.path(),
            post(
                move |state: State<AppState>, headers: HeaderMap, body: Body| {
                    run(state, operation, headers, body)
                },
            ),
        );
    }
    router.with_state(state)
}

/// The metrics router (`GET /metrics`), served on its own listener so the monitoring
/// namespace never reaches the operation endpoints.
pub fn metrics_router(metrics: Metrics) -> Router {
    Router::new()
        .route("/metrics", get(render_metrics))
        .with_state(metrics)
}

async fn render_metrics(State(metrics): State<Metrics>) -> Response {
    match metrics.render() {
        Ok(text) => ([(header::CONTENT_TYPE, "text/plain; version=0.0.4")], text).into_response(),
        Err(_) => ApiError::new(ErrorCode::Internal).into_response(),
    }
}

async fn health() -> Json<Value> {
    Json(json!({ "status": "ok", "version": env!("CARGO_PKG_VERSION") }))
}

async fn ready(State(state): State<AppState>) -> Response {
    let storage = tokio::time::timeout(state.ready_timeout, state.store.check()).await;
    if matches!(storage, Ok(Ok(()))) {
        (StatusCode::OK, Json(json!({ "status": "ready" }))).into_response()
    } else {
        (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(json!({ "status": "not_ready", "checks": { "storage": "unavailable" } })),
        )
            .into_response()
    }
}

/// Aborts a spawned job when the request stops waiting for it (timeout, client gone).
struct AbortOnDrop(tokio::task::AbortHandle);

impl Drop for AbortOnDrop {
    fn drop(&mut self) {
        self.0.abort();
    }
}

fn token_reason(error: TokenError) -> &'static str {
    match error {
        TokenError::Malformed => "token_malformed",
        TokenError::BadSignature => "token_bad_signature",
        TokenError::Expired => "token_expired",
        TokenError::NotYetValid => "token_not_yet_valid",
        TokenError::BadLifetime => "token_bad_lifetime",
        TokenError::BadNonce => "token_bad_nonce",
    }
}

fn bearer(headers: &HeaderMap) -> Option<&str> {
    headers
        .get(header::AUTHORIZATION)?
        .to_str()
        .ok()?
        .strip_prefix("Bearer ")
        .map(str::trim)
        .filter(|token| !token.is_empty())
}

fn reject(
    state: &AppState,
    operation: Operation,
    reason: &'static str,
    error: ApiError,
) -> ApiError {
    state.metrics.rejections.with_label_values(&[reason]).inc();
    tracing::warn!(
        operation = operation.as_str(),
        reason,
        code = error.code.as_str(),
        "request refused"
    );
    error
}

async fn handle(
    state: &AppState,
    operation: Operation,
    headers: &HeaderMap,
    body: Body,
) -> Result<(String, Value), ApiError> {
    let started = Instant::now();
    let Some(token) = bearer(headers) else {
        return Err(reject(
            state,
            operation,
            "token_missing",
            ErrorCode::Unauthorized.into(),
        ));
    };
    let policy = TokenPolicy {
        now: (state.clock)(),
        max_ttl_seconds: state.token_max_ttl_seconds,
        clock_skew_seconds: state.token_clock_skew_seconds,
    };
    let secrets: Vec<&[u8]> = state.secrets.iter().map(Vec::as_slice).collect();
    let claims = verify(token, &secrets, policy).map_err(|error| {
        reject(
            state,
            operation,
            token_reason(error),
            ErrorCode::Unauthorized.into(),
        )
    })?;
    // Single use: the nonce is spent by the first request that presents a valid token,
    // whatever happens to that request afterwards. The backend signs a fresh token for every
    // attempt, so a retry never trips this.
    match state.nonces.admit(&claims.nonce, claims.exp, policy.now) {
        Ok(()) => {}
        Err(ReplayError::Replayed) => {
            return Err(reject(
                state,
                operation,
                "token_replayed",
                ErrorCode::Unauthorized.into(),
            ))
        }
        Err(ReplayError::Full) => {
            return Err(reject(
                state,
                operation,
                "nonce_cache_full",
                ApiError::new(ErrorCode::Busy).with_retry_after(state.limits.retry_after_seconds),
            ))
        }
    }
    let limit = state.limits.max_request_bytes;
    let declared = headers
        .get(header::CONTENT_LENGTH)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.parse::<usize>().ok());
    if declared.is_some_and(|length| length > limit) {
        return Err(reject(
            state,
            operation,
            "too_large",
            ErrorCode::PayloadTooLarge.into(),
        ));
    }
    // One deadline covers the body read, the queue wait, and the run, so a client that
    // sends its body slowly cannot hold the connection open past the request timeout.
    let deadline = started + Duration::from_millis(state.limits.request_timeout_ms);
    let bytes = match tokio::time::timeout_at(deadline.into(), to_bytes(body, limit)).await {
        Ok(Ok(bytes)) => bytes,
        Ok(Err(_)) => {
            return Err(reject(
                state,
                operation,
                "too_large",
                ErrorCode::PayloadTooLarge.into(),
            ))
        }
        Err(_) => {
            return Err(reject(
                state,
                operation,
                "body_timeout",
                ErrorCode::Timeout.into(),
            ))
        }
    };
    let parsed: JobRequest = serde_json::from_slice(&bytes).map_err(|_| {
        reject(
            state,
            operation,
            "invalid",
            ErrorCode::InvalidRequest.into(),
        )
    })?;
    let request = parsed.validate().map_err(|error| {
        reject(
            state,
            operation,
            "invalid",
            ApiError::new(ErrorCode::InvalidRequest).with_field(error.field()),
        )
    })?;
    let request_id = request.request_id.clone();
    if let Err(mismatch) = authorize(&claims, operation, &request) {
        state.metrics.rejections.with_label_values(&["scope"]).inc();
        tracing::warn!(
            operation = operation.as_str(),
            request_id = %request_id,
            organization_id = %request.organization_id,
            document_id = %request.document_id,
            reason = mismatch.as_str(),
            "token scope refused"
        );
        return Err(ApiError::new(ErrorCode::Forbidden).with_request_id(&request_id));
    }
    let context = JobContext {
        operation,
        store: ScopedStore::new(
            state.store.clone(),
            &claims.prefix,
            state.limits.max_file_bytes,
        ),
        request,
        limits: state.limits,
        slot: None,
    };
    let job = async {
        let slot = state.limiter.acquire().await.map_err(|_| {
            reject(
                state,
                operation,
                "busy",
                ApiError::new(ErrorCode::Busy)
                    .with_request_id(&request_id)
                    .with_retry_after(state.limits.retry_after_seconds),
            )
        })?;
        // The whole job, including the synchronous `execute` call that builds its future,
        // runs in its own task: a panic is a JoinError, not a crashed connection. The slot
        // moves into the task, so it is freed only when the job's future is really dropped
        // (finished, panicked, or aborted), not merely when the request stops waiting.
        // CPU work handed to rayon or spawn_blocking keeps a clone of the slot
        // (`JobContext::slot`) until it has finished, because abort only stops async work.
        let slot = Arc::new(slot);
        let mut context = context;
        context.slot = Some(slot.clone());
        let executor = state.executor.clone();
        let task = tokio::spawn(async move {
            let _slot = slot;
            executor.execute(context).await
        });
        let _abort = AbortOnDrop(task.abort_handle());
        let joined = task.await;
        joined.unwrap_or_else(|_| {
            tracing::error!(
                operation = operation.as_str(),
                request_id = %request_id,
                "job panicked"
            );
            Err(ApiError::new(ErrorCode::Internal).with_request_id(&request_id))
        })
    };
    // The same deadline bounds queue wait and run; on expiry the job future is dropped,
    // which aborts the task (AbortOnDrop); the slot is freed once the task is torn down and
    // any blocking work holding a clone of it has ended.
    match tokio::time::timeout_at(deadline.into(), job).await {
        Ok(result) => result.map(|manifest| (request_id, manifest)),
        Err(_) => Err(ApiError::new(ErrorCode::Timeout).with_request_id(&request_id)),
    }
}

async fn run(
    State(state): State<AppState>,
    operation: Operation,
    headers: HeaderMap,
    body: Body,
) -> Response {
    let started = Instant::now();
    let result = handle(&state, operation, &headers, body).await;
    let outcome = match &result {
        Ok(_) => "ok",
        Err(error) => error.code.as_str(),
    };
    state
        .metrics
        .requests
        .with_label_values(&[operation.as_str(), outcome])
        .inc();
    state
        .metrics
        .duration
        .with_label_values(&[operation.as_str()])
        .observe(started.elapsed().as_secs_f64());
    tracing::info!(
        operation = operation.as_str(),
        outcome,
        duration_ms = started.elapsed().as_millis() as u64,
        "request finished"
    );
    match result {
        Ok((request_id, manifest)) => Json(json!({
            "request_id": request_id,
            "operation": operation.as_str(),
            "manifest": manifest,
        }))
        .into_response(),
        Err(error) => error.into_response(),
    }
}
