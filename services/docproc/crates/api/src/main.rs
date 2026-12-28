//! `rudix-docproc` binary. `rudix-docproc healthcheck` probes `/health` for the container
//! health check; `rudix-docproc worker` (internal, started by the service itself) runs one
//! PDFium job from stdin to stdout; with no argument it runs the service.

use std::process::ExitCode;

fn main() -> ExitCode {
    let command = std::env::args().nth(1);
    if command.as_deref() == Some(docproc_api::worker::WORKER_SUBCOMMAND) {
        let code = docproc_api::worker::child::run_worker();
        // Exit at once: the answer is written, and PDFium teardown is not waited for.
        std::process::exit(i32::from(code));
    }
    let Ok(runtime) = tokio::runtime::Runtime::new() else {
        eprintln!("rudix-docproc: cannot start the runtime");
        return ExitCode::FAILURE;
    };
    runtime.block_on(async move {
        if command.as_deref() == Some("healthcheck") {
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
    })
}
