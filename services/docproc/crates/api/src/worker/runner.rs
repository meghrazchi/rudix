//! The parent side: spawns one worker process per job, sends the request, reads the
//! answer, and makes sure the process is gone before the job slot is freed.
//!
//! The process is started with a cleared environment and `kill_on_drop`. When the job
//! future is dropped (request deadline, client gone) the process is killed, and a small
//! reaper task keeps the job slot until the process has exited, so `max_concurrent_jobs`
//! still bounds the live PDFium processes. Logs carry the exit status only.

use std::ffi::OsString;
use std::path::PathBuf;
use std::process::{ExitStatus, Stdio};
use std::time::Duration;

use docproc_telemetry::Metrics;
use tokio::io::AsyncWriteExt;
use tokio::process::{Child, Command};

use super::env::child_env;
use super::protocol::{
    encode_frame, from_payload, read_frame_async, to_payload, WorkerRequest, WorkerResponse,
    MAX_RESPONSE_BYTES,
};
use super::WORKER_SUBCOMMAND;
use crate::config::Config;

/// How long a worker that has answered may take to exit before it is killed.
pub const EXIT_GRACE: Duration = Duration::from_secs(5);

/// Why a job produced no answer.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WorkerFailure {
    /// The process could not be started.
    Spawn,
    /// The process died (signal, non-zero exit) or did not answer with a valid frame.
    Crashed,
}

/// Starts worker processes.
#[derive(Clone, Debug)]
pub struct WorkerRunner {
    program: PathBuf,
    args: Vec<OsString>,
    env: Vec<(String, String)>,
    metrics: Metrics,
}

/// A running worker and the slot it holds. Dropped before the process was reaped (the job
/// future was dropped), it kills the process and hands both to a reaper task.
struct Running<S: Send + 'static> {
    child: Option<Child>,
    slot: Option<S>,
    metrics: Metrics,
}

impl<S: Send + 'static> Running<S> {
    fn finish(&mut self, outcome: &str) {
        self.child = None;
        self.slot = None;
        self.metrics
            .worker_exits
            .with_label_values(&[outcome])
            .inc();
    }
}

impl<S: Send + 'static> Drop for Running<S> {
    fn drop(&mut self) {
        let Some(mut child) = self.child.take() else {
            return;
        };
        let slot = self.slot.take();
        self.metrics
            .worker_exits
            .with_label_values(&["killed"])
            .inc();
        let _ = child.start_kill();
        if let Ok(handle) = tokio::runtime::Handle::try_current() {
            handle.spawn(async move {
                let _ = child.wait().await;
                drop(slot);
            });
        }
        // Without a runtime `kill_on_drop` has already sent the signal; the slot goes now.
    }
}

fn log_failure(status: Option<ExitStatus>) {
    let code = status.and_then(|status| status.code());
    #[cfg(unix)]
    let signal = {
        use std::os::unix::process::ExitStatusExt;
        status.and_then(|status| status.signal())
    };
    #[cfg(not(unix))]
    let signal: Option<i32> = None;
    tracing::warn!(exit_code = ?code, signal = ?signal, "worker_failed");
}

impl WorkerRunner {
    /// A runner starting `program` with `args` and exactly the variables of `env`.
    pub fn new(
        program: impl Into<PathBuf>,
        args: Vec<OsString>,
        env: Vec<(String, String)>,
        metrics: Metrics,
    ) -> WorkerRunner {
        WorkerRunner {
            program: program.into(),
            args,
            env,
            metrics,
        }
    }

    /// A runner starting this binary's `worker` subcommand with the settings it needs.
    pub fn current_exe(config: &Config, metrics: Metrics) -> std::io::Result<WorkerRunner> {
        let program = std::env::current_exe()?;
        let env = child_env(config, &|name: &str| std::env::var(name).ok());
        Ok(WorkerRunner::new(
            program,
            vec![OsString::from(WORKER_SUBCOMMAND)],
            env,
            metrics,
        ))
    }

    /// The command of one worker: cleared environment, piped stdin and stdout, inherited
    /// stderr (logs), killed when dropped.
    pub fn command(&self) -> Command {
        let mut command = Command::new(&self.program);
        command
            .args(&self.args)
            .env_clear()
            .envs(self.env.iter().map(|(k, v)| (k.as_str(), v.as_str())))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .kill_on_drop(true);
        command
    }

    /// Runs `request` on `pdf` in a new worker. `slot` is held until the process has exited,
    /// also when this future is dropped before it completes.
    pub async fn run<S: Send + 'static>(
        &self,
        request: &WorkerRequest,
        pdf: &[u8],
        slot: S,
    ) -> Result<WorkerResponse, WorkerFailure> {
        let header = to_payload(request).map_err(|_| WorkerFailure::Spawn)?;
        let child = match self.command().spawn() {
            Ok(child) => child,
            Err(_) => {
                tracing::warn!("worker_spawn_failed");
                self.metrics
                    .worker_exits
                    .with_label_values(&["spawn_failed"])
                    .inc();
                return Err(WorkerFailure::Spawn);
            }
        };
        let mut running = Running {
            child: Some(child),
            slot: Some(slot),
            metrics: self.metrics.clone(),
        };
        let answer = exchange(&mut running, &header, pdf).await;
        let status = reap(&mut running).await;
        match (answer, status) {
            (Some(response), Some(status)) if status.success() => {
                running.finish("ok");
                Ok(response)
            }
            (_, status) => {
                log_failure(status);
                running.finish("crashed");
                Err(WorkerFailure::Crashed)
            }
        }
    }
}

/// Writes the request and reads the answer concurrently (a worker that answers early must
/// not block on a full stdin pipe). `None` when no valid answer came.
async fn exchange<S: Send + 'static>(
    running: &mut Running<S>,
    header: &[u8],
    pdf: &[u8],
) -> Option<WorkerResponse> {
    let child = running.child.as_mut()?;
    let mut stdin = child.stdin.take()?;
    let mut stdout = child.stdout.take()?;
    let write = async move {
        let prefix = (pdf.len() as u64).to_le_bytes();
        // A worker that exited early closes the pipe; the read below decides the outcome.
        let _ = async {
            stdin.write_all(&encode_frame(header)).await?;
            stdin.write_all(&prefix).await?;
            stdin.write_all(pdf).await?;
            stdin.shutdown().await
        }
        .await;
    };
    let read = async move {
        let payload = read_frame_async(&mut stdout, MAX_RESPONSE_BYTES)
            .await
            .ok()?;
        from_payload::<WorkerResponse>(&payload).ok()
    };
    let ((), answer) = tokio::join!(write, read);
    answer
}

/// Waits for the process to exit, killing it after [`EXIT_GRACE`].
async fn reap<S: Send + 'static>(running: &mut Running<S>) -> Option<ExitStatus> {
    let child = running.child.as_mut()?;
    match tokio::time::timeout(EXIT_GRACE, child.wait()).await {
        Ok(status) => status.ok(),
        Err(_) => {
            let _ = child.start_kill();
            let _ = child.wait().await;
            None
        }
    }
}

#[cfg(test)]
#[path = "runner_tests.rs"]
mod tests;
