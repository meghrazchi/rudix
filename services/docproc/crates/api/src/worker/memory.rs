//! The memory limit of a worker process, enforced by the service: PDFium has no memory
//! budget of its own, so the parent watches the worker's resident memory and kills it above
//! `DOCPROC_WORKER_MEMORY_BYTES`.
//!
//! Resident memory is read from `/proc/<pid>/status` (Linux, where the image runs). On other
//! systems there is no reading and no limit. The container's memory limit is the backstop.

use std::time::Duration;

/// How often the resident memory is read.
pub const POLL_INTERVAL: Duration = Duration::from_millis(50);

/// Reads the resident memory of a process in bytes; `None` when it cannot be read.
pub type MemoryProbe = fn(u32) -> Option<u64>;

/// The limit of one worker.
#[derive(Clone, Copy, Debug)]
pub struct MemoryLimit {
    /// Most resident bytes a worker may hold.
    pub max_bytes: u64,
    /// How the resident memory is read.
    pub probe: MemoryProbe,
}

impl MemoryLimit {
    /// A limit of `max_bytes`, read from the operating system.
    pub fn new(max_bytes: u64) -> MemoryLimit {
        MemoryLimit {
            max_bytes,
            probe: resident_bytes,
        }
    }

    /// Completes once process `pid` holds more than the limit; never completes otherwise.
    pub async fn exceeded(self, pid: u32) {
        let mut ticks = tokio::time::interval(POLL_INTERVAL);
        ticks.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
        loop {
            ticks.tick().await;
            if (self.probe)(pid).is_some_and(|bytes| bytes > self.max_bytes) {
                return;
            }
        }
    }
}

/// The `VmRSS` line of a `/proc/<pid>/status` text, in bytes.
fn parse_resident(status: &str) -> Option<u64> {
    let value = status
        .lines()
        .find_map(|line| line.strip_prefix("VmRSS:"))?;
    let kib: u64 = value.trim().strip_suffix("kB")?.trim().parse().ok()?;
    kib.checked_mul(1024)
}

/// The resident memory of `pid`; `None` when it has exited or the system has no `/proc`.
pub fn resident_bytes(pid: u32) -> Option<u64> {
    parse_resident(&std::fs::read_to_string(format!("/proc/{pid}/status")).ok()?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_resident_line_is_read_in_bytes() {
        let status = "Name:\tworker\nVmPeak:\t  9000 kB\nVmRSS:\t    2048 kB\nThreads:\t1\n";
        assert_eq!(parse_resident(status), Some(2048 * 1024));
        for unreadable in ["", "Name:\tworker\n", "VmRSS:\tmany kB\n", "VmRSS:\t12\n"] {
            assert_eq!(parse_resident(unreadable), None, "{unreadable:?}");
        }
        assert_eq!(parse_resident("VmRSS:\t18446744073709551615 kB\n"), None);
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn this_process_has_resident_memory() {
        assert!(resident_bytes(std::process::id()).is_some_and(|bytes| bytes > 0));
    }

    #[tokio::test]
    async fn the_watch_ends_only_above_the_limit() {
        let at_most = |max_bytes| MemoryLimit {
            max_bytes,
            probe: |_| Some(100),
        };
        let wait = Duration::from_millis(200);
        assert!(tokio::time::timeout(wait, at_most(99).exceeded(1))
            .await
            .is_ok());
        assert!(tokio::time::timeout(wait, at_most(100).exceeded(1))
            .await
            .is_err());
        let unreadable = MemoryLimit {
            max_bytes: 0,
            probe: |_| None,
        };
        assert!(tokio::time::timeout(wait, unreadable.exceeded(1))
            .await
            .is_err());
    }
}
