//! The parent side: spawns one worker process per job, sends the request, reads the
//! answer, and makes sure the process is gone before the job slot is freed.
//!
//! The process is started with a cleared environment and `kill_on_drop`. When the job
//! future is dropped (request deadline, client gone) the process is killed, and a small
//! reaper task keeps the job slot until the process has exited, so `max_concurrent_jobs`
//! still bounds the live PDFium processes. Logs carry the exit status only.
//!
//! The worker gets no parent-death signal (that needs a platform call the workspace does
//! not make). In the image the service is PID 1, so its workers end with the container;
//! elsewhere a worker whose parent died ends at its next pipe write or when its job ends.

use std::ffi::OsString;
use std::path::PathBuf;
use std::process::{ExitStatus, Stdio};
use std::time::Duration;

use docproc_telemetry::Metrics;
use tokio::io::AsyncWriteExt;
use tokio::process::{Child, Command};

use super::child::EXIT_SETUP;
use super::env::child_env;
use super::memory::MemoryLimit;
use super::protocol::{
    encode_frame, from_payload, read_frame_async, to_payload, WorkerRequest, WorkerResponse,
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
    /// The worker could not set itself up (PDFium does not bind, a pool does not start): a
    /// deployment fault, not a property of the document.
    Setup,
    /// The process died (signal, non-zero exit) or did not answer with a valid frame.
    Crashed,
    /// The worker grew past its memory limit and was killed.
    MemoryLimit,
}

/// Starts worker processes.
#[derive(Clone, Debug)]
pub struct WorkerRunner {
    program: PathBuf,
    args: Vec<OsString>,
    env: Vec<(String, String)>,
    metrics: Metrics,
    exit_grace: Duration,
    memory_limit: Option<MemoryLimit>,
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
        // `killed` only when a still-running worker is killed; one that already exited is
        // just reaped.
        if matches!(child.try_wait(), Ok(None)) {
            self.metrics
                .worker_exits
                .with_label_values(&["killed"])
                .inc();
            let _ = child.start_kill();
        }
        if let Ok(handle) = tokio::runtime::Handle::try_current() {
            handle.spawn(async move {
                let _ = child.wait().await;
                drop(slot);
            });
        }
        // Without a runtime `kill_on_drop` has already sent the signal; the slot goes now.
    }
}

/// How a worker ended after the exchange.
#[derive(Clone, Copy, Debug)]
enum Ended {
    /// It exited by itself.
    Exited(ExitStatus),
    /// It was still running after the grace period and was killed.
    KilledAfterGrace,
    /// Its status could not be read.
    Unknown,
}

fn log_failure(ended: Ended) {
    let status = match ended {
        Ended::Exited(status) => Some(status),
        Ended::KilledAfterGrace | Ended::Unknown => None,
    };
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

/// The outcome of a job from its answer and how the worker ended.
fn outcome(answer: Option<WorkerResponse>, ended: Ended) -> Result<WorkerResponse, WorkerFailure> {
    match (answer, ended) {
        (Some(response), Ended::Exited(status)) if status.success() => Ok(response),
        // A valid answer is used even if the worker then hung and had to be killed.
        (Some(response), Ended::KilledAfterGrace) => Ok(response),
        (None, Ended::Exited(status)) if status.code() == Some(i32::from(EXIT_SETUP)) => {
            Err(WorkerFailure::Setup)
        }
        _ => Err(WorkerFailure::Crashed),
    }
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
            exit_grace: EXIT_GRACE,
            memory_limit: None,
        }
    }

    /// The same runner killing a worker whose resident memory exceeds `limit`.
    pub fn with_memory_limit(mut self, limit: MemoryLimit) -> WorkerRunner {
        self.memory_limit = Some(limit);
        self
    }

    /// The same runner with another grace period for a worker that has answered.
    pub fn with_exit_grace(mut self, exit_grace: Duration) -> WorkerRunner {
        self.exit_grace = exit_grace;
        self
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
        )
        .with_memory_limit(MemoryLimit::new(config.worker_memory_bytes)))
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

    /// Runs `request` on `pdf` in a new worker, accepting an answer of at most
    /// `max_response_bytes`. `slot` is held until the process has exited, also when this
    /// future is dropped before it completes.
    pub async fn run<S: Send + 'static>(
        &self,
        request: &WorkerRequest,
        pdf: &[u8],
        max_response_bytes: u64,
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
        let pid = running.child.as_ref().and_then(Child::id);
        let limit = self.memory_limit;
        let too_large = async move {
            match (limit, pid) {
                (Some(limit), Some(pid)) => limit.exceeded(pid).await,
                _ => std::future::pending().await,
            }
        };
        let answer = tokio::select! {
            biased;
            answer = exchange(&mut running, &header, pdf, max_response_bytes) => Ok(answer),
            () = too_large => Err(WorkerFailure::MemoryLimit),
        };
        let result = match answer {
            Ok(answer) => {
                let ended = reap(&mut running, self.exit_grace).await;
                let result = outcome(answer, ended);
                if result == Err(WorkerFailure::Crashed) {
                    log_failure(ended);
                }
                result
            }
            Err(failure) => {
                reap(&mut running, Duration::ZERO).await;
                Err(failure)
            }
        };
        match result {
            Ok(_) => running.finish("ok"),
            Err(WorkerFailure::Setup) => {
                tracing::error!("worker_setup_failed");
                running.finish("setup_failed");
            }
            Err(WorkerFailure::MemoryLimit) => {
                tracing::warn!("worker_memory_limit");
                running.finish("memory_limit");
            }
            Err(_) => running.finish("crashed"),
        }
        result
    }
}

/// Writes the request and reads the answer concurrently (a worker that answers early must
/// not block on a full stdin pipe). `None` when no valid answer came.
async fn exchange<S: Send + 'static>(
    running: &mut Running<S>,
    header: &[u8],
    pdf: &[u8],
    max_response_bytes: u64,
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
        let payload = read_frame_async(&mut stdout, max_response_bytes)
            .await
            .ok()?;
        from_payload::<WorkerResponse>(&payload).ok()
    };
    let ((), answer) = tokio::join!(write, read);
    answer
}

/// Waits for the process to exit, killing it after `grace`.
async fn reap<S: Send + 'static>(running: &mut Running<S>, grace: Duration) -> Ended {
    let Some(child) = running.child.as_mut() else {
        return Ended::Unknown;
    };
    match tokio::time::timeout(grace, child.wait()).await {
        Ok(Ok(status)) => Ended::Exited(status),
        Ok(Err(_)) => Ended::Unknown,
        Err(_) => {
            let _ = child.start_kill();
            let _ = child.wait().await;
            Ended::KilledAfterGrace
        }
    }
}

#[cfg(test)]
#[path = "runner_tests.rs"]
mod tests;
