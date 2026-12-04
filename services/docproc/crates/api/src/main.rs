//! `rudix-docproc` binary. `rudix-docproc healthcheck` probes `/health` for the container
//! health check; with no argument it runs the service.

use std::process::ExitCode;

#[tokio::main]
async fn main() -> ExitCode {
    if std::env::args().nth(1).as_deref() == Some("healthcheck") {
        let bind = std::env::var("DOCPROC_BIND_ADDR")
            .ok()
            .and_then(|value| value.parse().ok())
            .unwrap_or_else(|| std::net::SocketAddr::from(([0, 0, 0, 0], 8091)));
        return if docproc_api::healthcheck(bind).await {
            ExitCode::SUCCESS
        } else {
            ExitCode::FAILURE
        };
    }
    match docproc_api::run_from_env().await {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("rudix-docproc: {message}");
            ExitCode::FAILURE
        }
    }
}
