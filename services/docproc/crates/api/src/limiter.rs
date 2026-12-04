//! Concurrency cap with a bounded queue: `max_concurrent_jobs` run, `max_queued_jobs` wait,
//! anything beyond is refused at once (`429` with `Retry-After`).

use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;

use docproc_telemetry::Metrics;
use tokio::sync::{OwnedSemaphorePermit, Semaphore};

/// The queue is full.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct QueueFull;

/// Hands out job slots.
#[derive(Debug)]
pub struct JobLimiter {
    semaphore: Arc<Semaphore>,
    queued: AtomicUsize,
    max_queued: usize,
    metrics: Metrics,
}

/// A running job's slot; frees the slot and updates the gauge on drop.
#[derive(Debug)]
pub struct JobSlot {
    _permit: OwnedSemaphorePermit,
    metrics: Metrics,
}

impl Drop for JobSlot {
    fn drop(&mut self) {
        self.metrics.jobs_in_flight.dec();
    }
}

/// Keeps the queued count right when a waiting request is cancelled (client gone, timeout).
struct QueueTicket<'a> {
    limiter: &'a JobLimiter,
}

impl Drop for QueueTicket<'_> {
    fn drop(&mut self) {
        self.limiter.queued.fetch_sub(1, Ordering::SeqCst);
        self.limiter.metrics.jobs_queued.dec();
    }
}

impl JobLimiter {
    /// A limiter with `max_concurrent` slots and room for `max_queued` waiters.
    pub fn new(max_concurrent: usize, max_queued: usize, metrics: Metrics) -> JobLimiter {
        JobLimiter {
            semaphore: Arc::new(Semaphore::new(max_concurrent)),
            queued: AtomicUsize::new(0),
            max_queued,
            metrics,
        }
    }

    /// Jobs waiting now.
    pub fn queued(&self) -> usize {
        self.queued.load(Ordering::SeqCst)
    }

    fn slot(&self, permit: OwnedSemaphorePermit) -> JobSlot {
        self.metrics.jobs_in_flight.inc();
        JobSlot {
            _permit: permit,
            metrics: self.metrics.clone(),
        }
    }

    /// A free slot at once, else a place in the queue, else [`QueueFull`].
    pub async fn acquire(&self) -> Result<JobSlot, QueueFull> {
        if let Ok(permit) = self.semaphore.clone().try_acquire_owned() {
            return Ok(self.slot(permit));
        }
        let previous = self.queued.fetch_add(1, Ordering::SeqCst);
        self.metrics.jobs_queued.inc();
        let ticket = QueueTicket { limiter: self };
        if previous >= self.max_queued {
            return Err(QueueFull);
        }
        let permit = self.semaphore.clone().acquire_owned().await;
        drop(ticket);
        // The semaphore is never closed, so acquiring cannot fail; treat it as full if it did.
        permit
            .map(|permit| self.slot(permit))
            .map_err(|_| QueueFull)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    fn metrics() -> Metrics {
        match Metrics::new("test") {
            Ok(metrics) => metrics,
            Err(_) => unreachable!("metrics registration failed"),
        }
    }

    #[tokio::test]
    async fn runs_queues_and_refuses() {
        let metrics = metrics();
        let limiter = Arc::new(JobLimiter::new(1, 1, metrics.clone()));
        let first = limiter.acquire().await;
        assert!(first.is_ok());
        assert_eq!(metrics.jobs_in_flight.get(), 1);
        let waiter = {
            let limiter = limiter.clone();
            tokio::spawn(async move { limiter.acquire().await.map(|_| ()) })
        };
        tokio::time::sleep(Duration::from_millis(20)).await;
        assert_eq!(limiter.queued(), 1);
        assert_eq!(metrics.jobs_queued.get(), 1);
        assert_eq!(limiter.acquire().await.err(), Some(QueueFull));
        assert_eq!(limiter.queued(), 1);
        drop(first);
        assert_eq!(waiter.await.ok(), Some(Ok(())));
        assert_eq!(limiter.queued(), 0);
        assert_eq!(metrics.jobs_queued.get(), 0);
        assert_eq!(metrics.jobs_in_flight.get(), 0);
    }

    #[tokio::test]
    async fn cancelled_waiters_leave_the_queue() {
        let metrics = metrics();
        let limiter = Arc::new(JobLimiter::new(1, 4, metrics.clone()));
        let held = limiter.acquire().await;
        let cancelled = tokio::time::timeout(Duration::from_millis(20), limiter.acquire()).await;
        assert!(cancelled.is_err());
        assert_eq!(limiter.queued(), 0);
        assert_eq!(metrics.jobs_queued.get(), 0);
        drop(held);
    }

    #[tokio::test]
    async fn zero_queue_refuses_when_busy() {
        let limiter = JobLimiter::new(1, 0, metrics());
        let held = limiter.acquire().await;
        assert!(held.is_ok());
        assert_eq!(limiter.acquire().await.err(), Some(QueueFull));
        assert_eq!(limiter.queued(), 0);
    }
}
