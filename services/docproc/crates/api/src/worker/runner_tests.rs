//! The runner against fake workers: `/bin/sh -c` scripts stand in for the `worker`
//! subcommand, so no test hook lives in the production worker.

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;

use docproc_core::ocr::{OcrPage, PageWarning};

use super::*;
use crate::limiter::JobLimiter;
use crate::worker::child::EXIT_SETUP;
use crate::worker::protocol::{read_frame, OcrRequest, MAX_HEADER_BYTES, MAX_RESPONSE_BYTES};

const CAP: u64 = MAX_RESPONSE_BYTES;

fn metrics() -> Metrics {
    match Metrics::new("test") {
        Ok(metrics) => metrics,
        Err(_) => unreachable!("metrics registration failed"),
    }
}

/// A fresh path in the temp directory (removed by [`Scratch`]'s drop).
struct Scratch(PathBuf);

impl Scratch {
    fn new(name: &str) -> Scratch {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let n = NEXT.fetch_add(1, Ordering::SeqCst);
        let id = std::process::id();
        Scratch(std::env::temp_dir().join(format!("docproc-runner-{id}-{n}-{name}")))
    }

    fn path(&self) -> &Path {
        &self.0
    }

    fn arg(&self) -> OsString {
        self.0.clone().into_os_string()
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

fn shell(script: &str, extra: &[OsString], metrics: &Metrics) -> WorkerRunner {
    let mut args = vec![OsString::from("-c"), OsString::from(script), "sh".into()];
    args.extend_from_slice(extra);
    WorkerRunner::new(
        "/bin/sh",
        args,
        vec![("DOCPROC_LOG_LEVEL".into(), "info".into())],
        metrics.clone(),
    )
}

fn request() -> WorkerRequest {
    WorkerRequest::Ocr(OcrRequest {
        pages: vec![1, 2],
        languages: "eng".into(),
        dpi: 300,
        page_timeout_ms: 1000,
        max_page_pixels: 1000,
        max_in_flight: 1,
    })
}

fn answer() -> WorkerResponse {
    WorkerResponse::Ocr {
        pages: vec![
            OcrPage::completed(1, "Hello", 90, 5),
            OcrPage::failed(2, PageWarning::PageOutOfRange, 0),
        ],
    }
}

fn answer_file() -> Scratch {
    let file = Scratch::new("answer");
    let payload = to_payload(&answer()).unwrap_or_default();
    assert!(std::fs::write(file.path(), encode_frame(&payload)).is_ok());
    file
}

fn exits(metrics: &Metrics, outcome: &str) -> u64 {
    metrics.worker_exits.with_label_values(&[outcome]).get()
}

#[tokio::test]
async fn a_worker_answer_is_returned_and_the_request_is_framed() {
    let metrics = metrics();
    let answer_file = answer_file();
    let stdin_copy = Scratch::new("stdin");
    let runner = shell(
        "cat > \"$2\"; cat \"$1\"",
        &[answer_file.arg(), stdin_copy.arg()],
        &metrics,
    );
    let slot = Arc::new(());
    let result = runner
        .run(&request(), b"%PDF-1.7 fake", CAP, slot.clone())
        .await;
    assert_eq!(result, Ok(answer()));
    assert_eq!(Arc::strong_count(&slot), 1, "slot released after exit");
    assert_eq!(exits(&metrics, "ok"), 1);
    let sent = std::fs::read(stdin_copy.path()).unwrap_or_default();
    let mut reader = sent.as_slice();
    let header = read_frame(&mut reader, MAX_HEADER_BYTES).unwrap_or_default();
    assert_eq!(from_payload::<WorkerRequest>(&header).ok(), Some(request()));
    assert_eq!(
        read_frame(&mut reader, 64).unwrap_or_default(),
        b"%PDF-1.7 fake"
    );
}

#[tokio::test]
async fn a_worker_that_never_answers_is_killed_and_holds_the_slot_until_it_exits() {
    let metrics = metrics();
    let limiter = JobLimiter::new(1, 1, metrics.clone());
    let Ok(slot) = limiter.acquire().await else {
        unreachable!("a free slot");
    };
    let pid_file = Scratch::new("pid");
    let runner = shell(
        "echo $$ > \"$1\"; exec sleep 30",
        &[pid_file.arg()],
        &metrics,
    );
    let request = request();
    let job = runner.run(&request, b"%PDF-1.7", CAP, slot);
    let timed_out = tokio::time::timeout(Duration::from_millis(500), job).await;
    assert!(timed_out.is_err());
    // The job future is gone but the worker has not been reaped yet: the slot is held.
    assert_eq!(metrics.jobs_in_flight.get(), 1);
    assert_eq!(exits(&metrics, "killed"), 1);
    let next = tokio::time::timeout(Duration::from_secs(10), limiter.acquire()).await;
    assert!(
        matches!(next, Ok(Ok(_))),
        "slot freed once the worker exited"
    );
    let pid = std::fs::read_to_string(pid_file.path()).unwrap_or_default();
    assert!(!pid.trim().is_empty());
    let alive = std::process::Command::new("/bin/kill")
        .args(["-0", pid.trim()])
        .stderr(Stdio::null())
        .status()
        .map(|status| status.success())
        .unwrap_or(true);
    assert!(!alive, "the worker process is gone");
}

#[tokio::test]
async fn abnormal_exits_are_crashes() {
    let answer_file = answer_file();
    let cases = [
        ("cat > /dev/null; kill -9 $$", "signal"),
        ("cat > /dev/null; printf garbage", "garbage"),
        ("cat > /dev/null; exit 0", "no answer"),
        (
            "cat > /dev/null; cat \"$1\"; exit 3",
            "non-zero exit after an answer",
        ),
        ("exit 1", "exits without reading"),
    ];
    for (script, case) in cases {
        let metrics = metrics();
        let runner = shell(script, &[answer_file.arg()], &metrics);
        let slot = Arc::new(());
        let result = runner.run(&request(), b"%PDF-1.7", CAP, slot.clone()).await;
        assert_eq!(result, Err(WorkerFailure::Crashed), "{case}");
        assert_eq!(Arc::strong_count(&slot), 1, "{case}");
        assert_eq!(exits(&metrics, "crashed"), 1, "{case}");
    }
}

#[tokio::test]
async fn a_worker_that_cannot_set_itself_up_is_a_setup_failure() {
    let metrics = metrics();
    let runner = shell(
        &format!("cat > /dev/null; exit {EXIT_SETUP}"),
        &[],
        &metrics,
    );
    let slot = Arc::new(());
    let result = runner.run(&request(), b"%PDF-1.7", CAP, slot.clone()).await;
    assert_eq!(result, Err(WorkerFailure::Setup));
    assert_eq!(Arc::strong_count(&slot), 1);
    assert_eq!(exits(&metrics, "setup_failed"), 1);
    assert_eq!(exits(&metrics, "crashed"), 0);
}

#[tokio::test]
async fn a_valid_answer_is_used_when_the_worker_then_hangs() {
    let metrics = metrics();
    let answer_file = answer_file();
    let runner = shell(
        "cat > /dev/null; cat \"$1\"; exec sleep 30",
        &[answer_file.arg()],
        &metrics,
    )
    .with_exit_grace(Duration::from_millis(200));
    let slot = Arc::new(());
    let result = runner.run(&request(), b"%PDF-1.7", CAP, slot.clone()).await;
    assert_eq!(result, Ok(answer()));
    assert_eq!(
        Arc::strong_count(&slot),
        1,
        "reaped before the slot is freed"
    );
    assert_eq!(exits(&metrics, "ok"), 1);
    assert_eq!(exits(&metrics, "crashed"), 0);
    assert_eq!(exits(&metrics, "killed"), 0);
}

#[tokio::test]
async fn a_worker_that_already_exited_is_not_counted_as_killed() {
    let metrics = metrics();
    // The shell exits at once; a background child keeps stdout open, so the answer never
    // comes and the job future is dropped after the worker itself has ended.
    let runner = shell("sleep 2 & exit 0", &[], &metrics);
    let request = request();
    let job = runner.run(&request, b"%PDF-1.7", CAP, ());
    let timed_out = tokio::time::timeout(Duration::from_millis(500), job).await;
    assert!(timed_out.is_err());
    assert_eq!(exits(&metrics, "killed"), 0);
}

#[tokio::test]
async fn an_answer_over_the_cap_is_a_crash() {
    let metrics = metrics();
    let answer_file = answer_file();
    let runner = shell(
        "cat > /dev/null; cat \"$1\"",
        &[answer_file.arg()],
        &metrics,
    );
    let result = runner.run(&request(), b"%PDF-1.7", 16, ()).await;
    assert_eq!(result, Err(WorkerFailure::Crashed));
}

#[tokio::test]
async fn an_early_exit_while_a_large_pdf_is_written_does_not_hang() {
    let metrics = metrics();
    let runner = shell("exit 1", &[], &metrics);
    // Far larger than a pipe buffer: the write fails with a closed pipe instead of blocking.
    let pdf = vec![b'%'; 1024 * 1024];
    let request = request();
    let run = runner.run(&request, &pdf, CAP, ());
    let result = tokio::time::timeout(Duration::from_secs(10), run).await;
    assert_eq!(result.ok(), Some(Err(WorkerFailure::Crashed)));
    assert_eq!(exits(&metrics, "crashed"), 1);
}

#[tokio::test]
async fn a_worker_that_cannot_start_is_a_spawn_failure() {
    let metrics = metrics();
    let runner = WorkerRunner::new(
        "/nonexistent/rudix-docproc-worker",
        vec!["worker".into()],
        Vec::new(),
        metrics.clone(),
    );
    let slot = Arc::new(());
    let result = runner.run(&request(), b"%PDF-1.7", CAP, slot.clone()).await;
    assert_eq!(result, Err(WorkerFailure::Spawn));
    assert_eq!(Arc::strong_count(&slot), 1);
    assert_eq!(exits(&metrics, "spawn_failed"), 1);
}

#[tokio::test]
async fn the_worker_environment_is_cleared_to_the_allowlist() {
    let metrics = metrics();
    let runner = shell("", &[], &metrics);
    let command = runner.command();
    let envs: Vec<(String, Option<String>)> = command
        .as_std()
        .get_envs()
        .map(|(k, v)| {
            (
                k.to_string_lossy().into_owned(),
                v.map(|v| v.to_string_lossy().into_owned()),
            )
        })
        .collect();
    assert_eq!(
        envs,
        vec![("DOCPROC_LOG_LEVEL".to_string(), Some("info".to_string()))]
    );
    // What the process actually sees: the allowlist and the shell's own variables only.
    let env_file = Scratch::new("env");
    let answer_file = answer_file();
    let runner = shell(
        "env > \"$2\"; cat > /dev/null; cat \"$1\"",
        &[answer_file.arg(), env_file.arg()],
        &metrics,
    );
    assert!(runner.run(&request(), b"%PDF-1.7", CAP, ()).await.is_ok());
    let seen = std::fs::read_to_string(env_file.path()).unwrap_or_default();
    let names: BTreeSet<&str> = seen
        .lines()
        .filter_map(|line| line.split_once('=').map(|(name, _)| name))
        .filter(|name| !matches!(*name, "PWD" | "SHLVL" | "_" | "OLDPWD"))
        .collect();
    assert_eq!(names, BTreeSet::from(["DOCPROC_LOG_LEVEL"]));
}

#[test]
fn the_service_runner_starts_this_binary_as_a_worker() {
    const SECRET: &str = "0123456789abcdef0123456789abcdef";
    let env: std::collections::HashMap<&str, &str> = [
        ("DOCPROC_SHARED_SECRET", SECRET),
        ("DOCPROC_S3_ENDPOINT", "http://seaweedfs:8333"),
        ("DOCPROC_S3_BUCKET", "documents"),
        ("DOCPROC_S3_ACCESS_KEY", "docproc"),
        ("DOCPROC_S3_SECRET_KEY", "docproc-secret-key"),
    ]
    .into();
    let Ok(config) = Config::from_lookup(&|name: &str| env.get(name).map(|v| v.to_string())) else {
        unreachable!("config refused");
    };
    let Ok(runner) = WorkerRunner::current_exe(&config, metrics()) else {
        unreachable!("current exe");
    };
    let command = runner.command();
    let std = command.as_std();
    assert_eq!(
        std.get_args().collect::<Vec<_>>(),
        vec![std::ffi::OsStr::new(WORKER_SUBCOMMAND)]
    );
    for (name, value) in std.get_envs() {
        let name = name.to_string_lossy();
        let value = value
            .map(|v| v.to_string_lossy().into_owned())
            .unwrap_or_default();
        assert!(
            !name.contains("SECRET") && !name.starts_with("DOCPROC_S3"),
            "{name}"
        );
        assert!(!value.contains("docproc-secret-key"), "{name}");
        assert!(!value.contains("0123456789abcdef"), "{name}");
    }
}

#[tokio::test]
async fn a_worker_above_its_memory_limit_is_killed_and_reaped() {
    let metrics = metrics();
    let runner = shell("exec sleep 30", &[], &metrics).with_memory_limit(MemoryLimit {
        max_bytes: 100,
        probe: |_| Some(101),
    });
    let slot = Arc::new(());
    let started = std::time::Instant::now();
    let result = runner.run(&request(), b"%PDF-1.7", CAP, slot.clone()).await;
    assert_eq!(result, Err(WorkerFailure::MemoryLimit));
    assert!(
        started.elapsed() < Duration::from_secs(20),
        "not waited for"
    );
    assert_eq!(Arc::strong_count(&slot), 1, "slot released after exit");
    assert_eq!(exits(&metrics, "memory_limit"), 1);
    assert_eq!(exits(&metrics, "crashed"), 0);
}

#[tokio::test]
async fn a_worker_below_its_memory_limit_answers() {
    let metrics = metrics();
    let file = answer_file();
    let runner = shell(
        "cat > /dev/null; sleep 0.2; cat \"$1\"",
        &[file.arg()],
        &metrics,
    )
    .with_memory_limit(MemoryLimit::new(1 << 40));
    let result = runner.run(&request(), b"%PDF-1.7", CAP, ()).await;
    assert_eq!(result, Ok(answer()));
    assert_eq!(exits(&metrics, "ok"), 1);
}

/// The real reading: a shell that fills a variable with 64 MiB passes a 32 MiB limit.
#[cfg(target_os = "linux")]
#[tokio::test]
async fn a_growing_process_is_measured_and_killed() {
    let metrics = metrics();
    let script = "cat > /dev/null; x=$(head -c 67108864 /dev/zero | tr '\\0' a); sleep 30; echo $x";
    let runner = shell(script, &[], &metrics).with_memory_limit(MemoryLimit::new(32 * 1024 * 1024));
    let result = runner.run(&request(), b"%PDF-1.7", CAP, ()).await;
    assert_eq!(result, Err(WorkerFailure::MemoryLimit));
    assert_eq!(exits(&metrics, "memory_limit"), 1);
}
