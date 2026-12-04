//! HTTP contract tests of the skeleton: auth, validation, tenant scoping, limits, safe errors,
//! health, readiness, metrics, and the serve loop.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

mod common;

use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;

use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use common::*;
use docproc_api::app::metrics_router;
use docproc_api::executor::{Executor, JobContext, JobFuture, NotImplementedExecutor};
use docproc_api::{healthcheck, serve};
use docproc_core::token::sign;
use docproc_core::Operation;
use http_body_util::BodyExt;
use serde_json::json;
use tower::ServiceExt;

/// Waits until released, or forever.
#[derive(Debug, Default)]
struct BlockingExecutor {
    release: Arc<tokio::sync::Notify>,
}

impl Executor for BlockingExecutor {
    fn execute(&self, _context: JobContext) -> JobFuture {
        let release = self.release.clone();
        Box::pin(async move {
            release.notified().await;
            Ok(json!({}))
        })
    }
}

#[derive(Debug)]
struct PanickingExecutor;

impl Executor for PanickingExecutor {
    fn execute(&self, _context: JobContext) -> JobFuture {
        Box::pin(async move { panic!("parser exploded on hostile input") })
    }
}

/// Panics while building the job future, before any future is returned.
#[derive(Debug)]
struct SetupPanickingExecutor;

impl Executor for SetupPanickingExecutor {
    fn execute(&self, _context: JobContext) -> JobFuture {
        panic!("executor setup exploded on hostile input")
    }
}

/// Waits until the job slot is really freed: it moves into the job task and is released
/// when the aborted task is torn down.
async fn wait_for_idle_slots(state: &docproc_api::app::AppState) {
    for _ in 0..200 {
        if state.metrics.jobs_in_flight.get() == 0 {
            return;
        }
        tokio::time::sleep(Duration::from_millis(5)).await;
    }
    panic!("job slot was never freed");
}

#[tokio::test]
async fn valid_request_reaches_the_skeleton_executor() {
    let h = harness(Arc::new(NotImplementedExecutor), &[]);
    for op in Operation::ALL {
        let (status, value, _) =
            send(&h.state, post(op, Some(&token(&claims(op))), &body(ORG))).await;
        assert_eq!(status, StatusCode::NOT_IMPLEMENTED, "{op}");
        assert_eq!(error_code(&value), "not_implemented");
        assert_eq!(value["error"]["request_id"], "req-42");
        assert_eq!(value["error"]["retryable"], false);
    }
    let metrics = h.state.metrics.render().unwrap();
    assert!(metrics
        .contains("rudix_docproc_requests_total{operation=\"ocr\",outcome=\"not_implemented\"} 1"));
}

#[tokio::test]
async fn success_returns_the_manifest_and_the_store_is_scoped() {
    let h = harness(Arc::new(ReadingExecutor), &[]);
    let mut request = body(ORG);
    request["options"] = json!({"probe": format!("{}.pdf", prefix(OTHER_ORG))});
    let (status, value, _) = send(
        &h.state,
        post(
            Operation::Ocr,
            Some(&token(&claims(Operation::Ocr))),
            &request,
        ),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(value["request_id"], "req-42");
    assert_eq!(value["operation"], "ocr");
    assert_eq!(value["manifest"]["bytes"], 8);
    assert_eq!(value["manifest"]["max_pages"], 100);
    // Cross-organization: the job's store cannot read another tenant's object.
    assert_eq!(value["manifest"]["probe_read"], false);
    assert!(h
        .store
        .object(&format!("{}.pdf", prefix(OTHER_ORG)))
        .is_some());
}

#[tokio::test]
async fn previous_secret_is_accepted_during_rotation() {
    let h = harness(Arc::new(ReadingExecutor), &[]);
    let rotated = sign(&claims(Operation::Ocr), PREVIOUS.as_bytes()).unwrap();
    let (status, _, _) = send(&h.state, post(Operation::Ocr, Some(&rotated), &body(ORG))).await;
    assert_eq!(status, StatusCode::OK);
}

#[tokio::test]
async fn authentication_failures_are_401_without_detail() {
    let h = harness(Arc::new(ReadingExecutor), &[]);
    let mut expired = claims(Operation::Ocr);
    expired.iat = NOW - 200;
    expired.exp = NOW - 1;
    let wrong_secret = sign(&claims(Operation::Ocr), b"another-secret-another-secret-xx").unwrap();
    let cases: Vec<Option<String>> = vec![
        None,
        Some(String::new()),
        Some("not-a-token".into()),
        Some(wrong_secret),
        Some(token(&expired)),
    ];
    for token in cases {
        let (status, value, _) =
            send(&h.state, post(Operation::Ocr, token.as_deref(), &body(ORG))).await;
        assert_eq!(status, StatusCode::UNAUTHORIZED);
        assert_eq!(
            value,
            json!({"error": {"code": "unauthorized", "message": "Authentication failed", "retryable": false}})
        );
    }
    let basic = Request::post("/v1/ocr")
        .header(header::AUTHORIZATION, "Basic abc")
        .body(Body::from(body(ORG).to_string()))
        .unwrap();
    assert_eq!(send(&h.state, basic).await.0, StatusCode::UNAUTHORIZED);
    let metrics = h.state.metrics.render().unwrap();
    for reason in [
        "token_missing",
        "token_malformed",
        "token_bad_signature",
        "token_expired",
    ] {
        assert!(
            metrics.contains(&format!("reason=\"{reason}\"")),
            "{reason}"
        );
    }
}

#[tokio::test]
async fn scope_mismatches_are_403_including_cross_organization() {
    let h = harness(Arc::new(ReadingExecutor), &[]);
    // Token for OCR used on extract.
    let (status, value, _) = send(
        &h.state,
        post(
            Operation::Extract,
            Some(&token(&claims(Operation::Ocr))),
            &body(ORG),
        ),
    )
    .await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    assert_eq!(error_code(&value), "forbidden");
    // Token for org A, request for org B's object.
    let (status, value, _) = send(
        &h.state,
        post(
            Operation::Ocr,
            Some(&token(&claims(Operation::Ocr))),
            &body(OTHER_ORG),
        ),
    )
    .await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    assert_eq!(value["error"]["request_id"], "req-42");
    // A token whose claims name org A but whose prefix is org B's.
    let mut foreign = claims(Operation::Ocr);
    foreign.prefix = prefix(OTHER_ORG);
    let mut request = body(ORG);
    request["object_key"] = json!(format!("{}.pdf", prefix(OTHER_ORG)));
    let (status, _, _) = send(
        &h.state,
        post(Operation::Ocr, Some(&token(&foreign)), &request),
    )
    .await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    // Another object of the same organization, outside the signed prefix.
    let mut request = body(ORG);
    request["object_key"] = json!(format!("uploads/{ORG}/user/other.pdf"));
    let (status, _, _) = send(
        &h.state,
        post(
            Operation::Ocr,
            Some(&token(&claims(Operation::Ocr))),
            &request,
        ),
    )
    .await;
    assert_eq!(status, StatusCode::FORBIDDEN);
    assert!(h
        .state
        .metrics
        .render()
        .unwrap()
        .contains("rudix_docproc_rejections_total{reason=\"scope\"} 4"));
}

#[tokio::test]
async fn validation_failures_are_422_and_name_only_the_field() {
    let h = harness(Arc::new(ReadingExecutor), &[]);
    // A fresh token per request: nonces are single use.
    let auth = || token(&claims(Operation::Ocr));
    let mut bad_org = body(ORG);
    bad_org["organization_id"] = json!("org-secret-value");
    let (status, value, _) = send(&h.state, post(Operation::Ocr, Some(&auth()), &bad_org)).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    assert_eq!(value["error"]["field"], "organization_id");
    assert!(!value.to_string().contains("org-secret-value"));
    let mut traversal = body(ORG);
    traversal["object_key"] = json!("uploads/../../etc/passwd");
    let (_, value, _) = send(&h.state, post(Operation::Ocr, Some(&auth()), &traversal)).await;
    assert_eq!(value["error"]["field"], "object_key");
    let mut unknown = body(ORG);
    unknown["document_text"] = json!("private text");
    let (status, value, _) = send(&h.state, post(Operation::Ocr, Some(&auth()), &unknown)).await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    assert!(value["error"].get("field").is_none());
    assert!(!value.to_string().contains("private text"));
    let raw = Request::post("/v1/ocr")
        .header(header::AUTHORIZATION, format!("Bearer {}", auth()))
        .body(Body::from("{not json"))
        .unwrap();
    assert_eq!(
        send(&h.state, raw).await.0,
        StatusCode::UNPROCESSABLE_ENTITY
    );
}

#[tokio::test]
async fn oversized_bodies_are_413() {
    let h = harness(
        Arc::new(ReadingExecutor),
        &[("DOCPROC_MAX_REQUEST_BYTES", "256")],
    );
    // A fresh token per request: nonces are single use.
    let auth = || token(&claims(Operation::Ocr));
    let mut big = body(ORG);
    big["options"] = json!({"padding": "x".repeat(1024)});
    let (status, value, _) = send(&h.state, post(Operation::Ocr, Some(&auth()), &big)).await;
    assert_eq!(status, StatusCode::PAYLOAD_TOO_LARGE);
    assert_eq!(error_code(&value), "payload_too_large");
    // Without Content-Length (streamed body), the read limit still applies.
    let stream = futures_stream(vec![b"{".to_vec(); 300]);
    let streamed = Request::post("/v1/ocr")
        .header(header::AUTHORIZATION, format!("Bearer {}", auth()))
        .body(stream)
        .unwrap();
    assert_eq!(
        send(&h.state, streamed).await.0,
        StatusCode::PAYLOAD_TOO_LARGE
    );
}

fn futures_stream(chunks: Vec<Vec<u8>>) -> Body {
    let (tx, rx) =
        tokio::sync::mpsc::channel::<Result<axum::body::Bytes, std::io::Error>>(chunks.len());
    for chunk in chunks {
        tx.try_send(Ok(axum::body::Bytes::from(chunk))).unwrap();
    }
    drop(tx);
    Body::from_stream(ReceiverStream(rx))
}

struct ReceiverStream(tokio::sync::mpsc::Receiver<Result<axum::body::Bytes, std::io::Error>>);

impl futures_core::Stream for ReceiverStream {
    type Item = Result<axum::body::Bytes, std::io::Error>;
    fn poll_next(
        mut self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
    ) -> std::task::Poll<Option<Self::Item>> {
        self.0.poll_recv(cx)
    }
}

#[tokio::test]
async fn full_queue_is_429_with_retry_after() {
    let executor = Arc::new(BlockingExecutor::default());
    let h = harness(
        executor.clone(),
        &[
            ("DOCPROC_MAX_CONCURRENT_JOBS", "1"),
            ("DOCPROC_MAX_QUEUED_JOBS", "0"),
            ("DOCPROC_RETRY_AFTER_SECONDS", "7"),
        ],
    );
    // A fresh token per request: nonces are single use.
    let auth = || token(&claims(Operation::Ocr));
    let running = {
        let state = h.state.clone();
        let request = post(Operation::Ocr, Some(&auth()), &body(ORG));
        tokio::spawn(async move { send(&state, request).await.0 })
    };
    while h.state.metrics.jobs_in_flight.get() == 0 {
        tokio::time::sleep(Duration::from_millis(5)).await;
    }
    let (status, value, headers) =
        send(&h.state, post(Operation::Ocr, Some(&auth()), &body(ORG))).await;
    assert_eq!(status, StatusCode::TOO_MANY_REQUESTS);
    assert_eq!(error_code(&value), "busy");
    assert_eq!(value["error"]["retryable"], true);
    assert_eq!(headers.get(header::RETRY_AFTER).unwrap(), "7");
    executor.release.notify_one();
    assert_eq!(running.await.unwrap(), StatusCode::OK);
    assert_eq!(h.state.metrics.jobs_in_flight.get(), 0);
}

#[tokio::test]
async fn slow_jobs_time_out_and_free_their_slot() {
    let executor = Arc::new(BlockingExecutor::default());
    let h = harness(
        executor,
        &[
            ("DOCPROC_REQUEST_TIMEOUT_MS", "50"),
            ("DOCPROC_PAGE_TIMEOUT_MS", "10"),
            ("DOCPROC_MAX_CONCURRENT_JOBS", "1"),
        ],
    );
    let auth = token(&claims(Operation::Ocr));
    let (status, value, _) = send(&h.state, post(Operation::Ocr, Some(&auth), &body(ORG))).await;
    assert_eq!(status, StatusCode::GATEWAY_TIMEOUT);
    assert_eq!(error_code(&value), "timeout");
    assert_eq!(value["error"]["request_id"], "req-42");
    wait_for_idle_slots(&h.state).await;
    assert_eq!(h.state.limiter.queued(), 0);
}

#[tokio::test]
async fn panics_are_isolated_as_internal_errors() {
    let h = harness(Arc::new(PanickingExecutor), &[]);
    let auth = token(&claims(Operation::Ocr));
    let (status, value, _) = send(&h.state, post(Operation::Ocr, Some(&auth), &body(ORG))).await;
    assert_eq!(status, StatusCode::INTERNAL_SERVER_ERROR);
    assert_eq!(error_code(&value), "internal");
    assert!(!value.to_string().contains("hostile"));
    // The service keeps answering.
    assert_eq!(
        send(
            &h.state,
            Request::get("/health").body(Body::empty()).unwrap()
        )
        .await
        .0,
        StatusCode::OK
    );
}

#[tokio::test]
async fn synchronous_executor_panics_are_isolated_and_free_the_slot() {
    let h = harness(
        Arc::new(SetupPanickingExecutor),
        &[("DOCPROC_MAX_CONCURRENT_JOBS", "1")],
    );
    // A fresh token per request: nonces are single use.
    let auth = || token(&claims(Operation::Ocr));
    for _ in 0..2 {
        // The second request only succeeds in reaching the executor if the slot came back.
        let (status, value, _) =
            send(&h.state, post(Operation::Ocr, Some(&auth()), &body(ORG))).await;
        assert_eq!(status, StatusCode::INTERNAL_SERVER_ERROR);
        assert_eq!(error_code(&value), "internal");
        assert_eq!(value["error"]["request_id"], "req-42");
        assert!(!value.to_string().contains("hostile"));
        wait_for_idle_slots(&h.state).await;
    }
}

#[tokio::test]
async fn slow_bodies_time_out() {
    let h = harness(
        Arc::new(ReadingExecutor),
        &[
            ("DOCPROC_REQUEST_TIMEOUT_MS", "50"),
            ("DOCPROC_PAGE_TIMEOUT_MS", "10"),
        ],
    );
    let auth = token(&claims(Operation::Ocr));
    // The sender stays open and never sends the rest of the body.
    let (tx, rx) = tokio::sync::mpsc::channel::<Result<axum::body::Bytes, std::io::Error>>(1);
    tx.try_send(Ok(axum::body::Bytes::from_static(b"{")))
        .unwrap();
    let slow = Request::post("/v1/ocr")
        .header(header::AUTHORIZATION, format!("Bearer {auth}"))
        .body(Body::from_stream(ReceiverStream(rx)))
        .unwrap();
    let (status, value, _) = send(&h.state, slow).await;
    drop(tx);
    assert_eq!(status, StatusCode::GATEWAY_TIMEOUT);
    assert_eq!(error_code(&value), "timeout");
    assert_eq!(h.state.metrics.jobs_in_flight.get(), 0);
    assert!(h
        .state
        .metrics
        .render()
        .unwrap()
        .contains("rudix_docproc_rejections_total{reason=\"body_timeout\"} 1"));
}

#[tokio::test]
async fn health_ready_and_metrics() {
    let h = harness(Arc::new(NotImplementedExecutor), &[]);
    let (status, value, _) = send(
        &h.state,
        Request::get("/health").body(Body::empty()).unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(value["status"], "ok");
    let (status, value, _) = send(
        &h.state,
        Request::get("/ready").body(Body::empty()).unwrap(),
    )
    .await;
    assert_eq!(
        (status, value),
        (StatusCode::OK, json!({"status": "ready"}))
    );
    h.store.set_unavailable(true);
    let (status, value, _) = send(
        &h.state,
        Request::get("/ready").body(Body::empty()).unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
    assert_eq!(value["checks"]["storage"], "unavailable");
    // Metrics are not served on the API router.
    let (status, _, _) = send(
        &h.state,
        Request::get("/metrics").body(Body::empty()).unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    let response = metrics_router(h.state.metrics.clone())
        .oneshot(Request::get("/metrics").body(Body::empty()).unwrap())
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    assert!(response.headers()[header::CONTENT_TYPE]
        .to_str()
        .unwrap()
        .starts_with("text/plain"));
    let text = response.into_body().collect().await.unwrap().to_bytes();
    assert!(String::from_utf8_lossy(&text).contains("rudix_docproc_build_info{version=\"test\"} 1"));
}

#[tokio::test]
async fn serve_answers_over_tcp_and_shuts_down() {
    let h = harness(Arc::new(NotImplementedExecutor), &[]);
    let api = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let metrics = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address: SocketAddr = api.local_addr().unwrap();
    let (stop, stopped) = tokio::sync::oneshot::channel::<()>();
    let server = tokio::spawn(serve(api, metrics, h.state.clone(), async {
        let _ = stopped.await;
    }));
    assert!(healthcheck(SocketAddr::from(([0, 0, 0, 0], address.port()))).await);
    stop.send(()).unwrap();
    assert!(server.await.unwrap().is_ok());
    assert!(!healthcheck(address).await);
}

#[tokio::test]
async fn healthcheck_fails_on_a_non_200_answer() {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    tokio::spawn(async move {
        use tokio::io::AsyncWriteExt;
        if let Ok((mut socket, _)) = listener.accept().await {
            let _ = socket
                .write_all(b"HTTP/1.1 503 Service Unavailable\r\n\r\n")
                .await;
        }
    });
    assert!(!healthcheck(address).await);
}
