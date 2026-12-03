//! HTTP API of rudix-docproc (R15-02): routing, token authentication, tenant scoping,
//! limits, health, readiness, and metrics. Operations plug in through [`executor::Executor`].

pub mod app;
pub mod config;
pub mod error;
pub mod executor;
pub mod limiter;

use std::future::Future;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;

use docproc_storage::{ObjectStore, S3Store};
use docproc_telemetry::{init_tracing, Metrics};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};

use crate::app::{metrics_router, router, system_clock, AppState};
use crate::config::Config;
use crate::executor::{Executor, NotImplementedExecutor};
use crate::limiter::JobLimiter;

/// Builds the state from settings, a store, and an executor.
pub fn build_state(
    config: &Config,
    store: Arc<dyn ObjectStore>,
    executor: Arc<dyn Executor>,
    metrics: Metrics,
) -> AppState {
    AppState {
        secrets: Arc::new(config.secrets.clone()),
        token_max_ttl_seconds: config.token_max_ttl_seconds,
        token_clock_skew_seconds: config.token_clock_skew_seconds,
        limits: config.limits,
        store,
        executor,
        limiter: Arc::new(JobLimiter::new(
            config.limits.max_concurrent_jobs,
            config.limits.max_queued_jobs,
            metrics.clone(),
        )),
        metrics,
        ready_timeout: config.ready_timeout,
        clock: system_clock(),
    }
}

/// Serves the API and the metrics listener until `shutdown` resolves, then drains.
pub async fn serve<F>(
    api: TcpListener,
    metrics: TcpListener,
    state: AppState,
    shutdown: F,
) -> std::io::Result<()>
where
    F: Future<Output = ()> + Send + 'static,
{
    let (stop, _) = tokio::sync::broadcast::channel::<()>(1);
    let api_stop = stop.subscribe();
    let metrics_stop = stop.subscribe();
    let metrics_app = metrics_router(state.metrics.clone());
    let api_server = axum::serve(api, router(state)).with_graceful_shutdown(wait(api_stop));
    let metrics_server =
        axum::serve(metrics, metrics_app).with_graceful_shutdown(wait(metrics_stop));
    tokio::spawn(async move {
        shutdown.await;
        let _ = stop.send(());
    });
    let (api_result, metrics_result) = tokio::join!(api_server, metrics_server);
    api_result.and(metrics_result)
}

async fn wait(mut receiver: tokio::sync::broadcast::Receiver<()>) {
    let _ = receiver.recv().await;
}

/// Resolves on SIGTERM or Ctrl-C.
pub async fn shutdown_signal() {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    #[cfg(unix)]
    let terminate = async {
        match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            Ok(mut signal) => {
                signal.recv().await;
            }
            Err(_) => std::future::pending::<()>().await,
        }
    };
    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();
    tokio::select! {
        () = ctrl_c => {},
        () = terminate => {},
    }
}

/// `GET /health` on the loopback address of `bind`'s port; true on `200`. Used by the
/// container health check (`rudix-docproc healthcheck`), which has no curl.
pub async fn healthcheck(bind: SocketAddr) -> bool {
    let address = SocketAddr::from(([127, 0, 0, 1], bind.port()));
    let attempt = async {
        let mut stream = TcpStream::connect(address).await.ok()?;
        stream
            .write_all(b"GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
            .await
            .ok()?;
        let mut head = [0u8; 12];
        stream.read_exact(&mut head).await.ok()?;
        Some(head.starts_with(b"HTTP/1.1 200"))
    };
    matches!(
        tokio::time::timeout(Duration::from_secs(3), attempt).await,
        Ok(Some(true))
    )
}

/// Starts the service from the environment. Errors name a setting, never a value.
pub async fn run_from_env() -> Result<(), String> {
    let config = Config::from_env().map_err(|error| error.to_string())?;
    init_tracing(config.log_format, &config.log_level);
    let metrics = Metrics::new(env!("CARGO_PKG_VERSION")).map_err(|error| error.to_string())?;
    let store = S3Store::new(&config.s3).map_err(|error| error.to_string())?;
    let state = build_state(
        &config,
        Arc::new(store),
        Arc::new(NotImplementedExecutor),
        metrics,
    );
    let api = TcpListener::bind(config.bind_addr)
        .await
        .map_err(|_| "cannot bind DOCPROC_BIND_ADDR".to_string())?;
    let metrics_listener = TcpListener::bind(config.metrics_bind_addr)
        .await
        .map_err(|_| "cannot bind DOCPROC_METRICS_BIND_ADDR".to_string())?;
    tracing::info!(
        bind = %config.bind_addr,
        metrics_bind = %config.metrics_bind_addr,
        max_concurrent_jobs = config.limits.max_concurrent_jobs,
        max_queued_jobs = config.limits.max_queued_jobs,
        "rudix-docproc started"
    );
    serve(api, metrics_listener, state, shutdown_signal())
        .await
        .map_err(|_| "server error".to_string())?;
    tracing::info!("rudix-docproc stopped");
    Ok(())
}
