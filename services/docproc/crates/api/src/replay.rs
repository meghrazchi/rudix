//! Single-use token nonces (R15-07): replay protection.
//!
//! A verified token's nonce is admitted once; presenting it again before the token expires is
//! refused (`401`, reason `token_replayed`). After expiry the token is refused as expired
//! anyway, so a nonce is kept only until its token's `exp`. The cache is bounded: when it
//! holds `capacity` unexpired nonces a new one is refused as busy (`429`, the backend signs a
//! fresh token on retry) instead of evicting a live nonce, which would reopen a replay window.
//!
//! Nonces are kept as SHA-256 digests (fixed size whatever the nonce length) and never logged.
//! The cache is per process: with several replicas a captured token could be presented once
//! more to each other replica within its lifetime. Expiry uses the wall clock, so a clock
//! stepped forward and back can forget a nonce early; both are accepted risks in the threat
//! model (`docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md`).

use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap};
use std::sync::{Mutex, PoisonError};

use sha2::{Digest, Sha256};

/// Default `DOCPROC_NONCE_CACHE_SIZE`: about 10 MB at most, far above the job rate the
/// concurrency cap allows over the longest token lifetime.
pub const DEFAULT_NONCE_CACHE_SIZE: usize = 100_000;
/// Largest `DOCPROC_NONCE_CACHE_SIZE` accepted.
pub const MAX_NONCE_CACHE_SIZE: usize = 10_000_000;

/// Why a nonce was not admitted.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReplayError {
    /// The nonce was already used by an unexpired token.
    Replayed,
    /// The cache holds `capacity` unexpired nonces.
    Full,
}

type Key = [u8; 32];

#[derive(Debug, Default)]
struct Inner {
    seen: HashMap<Key, u64>,
    expiries: BinaryHeap<Reverse<(u64, Key)>>,
}

impl Inner {
    fn purge(&mut self, now: u64) {
        while let Some(Reverse((expires_at, key))) = self.expiries.peek().copied() {
            if expires_at > now {
                break;
            }
            self.expiries.pop();
            self.seen.remove(&key);
        }
    }
}

/// The nonces of the unexpired tokens this process has accepted.
#[derive(Debug)]
pub struct NonceCache {
    inner: Mutex<Inner>,
    capacity: usize,
}

impl NonceCache {
    /// A cache holding at most `capacity` nonces.
    pub fn new(capacity: usize) -> NonceCache {
        NonceCache {
            inner: Mutex::new(Inner::default()),
            capacity,
        }
    }

    /// Admits `nonce` of a token valid until `expires_at` (exclusive), at time `now`.
    pub fn admit(&self, nonce: &str, expires_at: u64, now: u64) -> Result<(), ReplayError> {
        let key: Key = Sha256::digest(nonce.as_bytes()).into();
        // A poisoned lock still holds a consistent map: every mutation below is complete
        // before anything that could panic.
        let mut inner = self.inner.lock().unwrap_or_else(PoisonError::into_inner);
        inner.purge(now);
        if inner.seen.contains_key(&key) {
            return Err(ReplayError::Replayed);
        }
        if inner.seen.len() >= self.capacity {
            return Err(ReplayError::Full);
        }
        inner.seen.insert(key, expires_at);
        inner.expiries.push(Reverse((expires_at, key)));
        Ok(())
    }

    /// Nonces held now (expired ones are dropped on the next admission).
    pub fn len(&self) -> usize {
        self.inner
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .seen
            .len()
    }

    /// Whether no nonce is held.
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_nonce_is_admitted_once_until_its_token_expires() {
        let cache = NonceCache::new(4);
        assert!(cache.is_empty());
        assert_eq!(cache.admit("nonce-a", 110, 100), Ok(()));
        assert_eq!(cache.admit("nonce-a", 110, 101), Err(ReplayError::Replayed));
        // A different expiry does not make the same nonce new.
        assert_eq!(cache.admit("nonce-a", 200, 109), Err(ReplayError::Replayed));
        assert_eq!(cache.admit("nonce-b", 110, 101), Ok(()));
        assert_eq!(cache.len(), 2);
        // At `exp` the token is expired; its nonce is dropped and may be admitted again
        // (the verifier refuses the old token itself as expired).
        assert_eq!(cache.admit("nonce-a", 300, 110), Ok(()));
        assert_eq!(cache.len(), 1);
    }

    #[test]
    fn a_full_cache_refuses_instead_of_evicting_live_nonces() {
        let cache = NonceCache::new(2);
        assert_eq!(cache.admit("one", 150, 100), Ok(()));
        assert_eq!(cache.admit("two", 120, 100), Ok(()));
        assert_eq!(cache.admit("three", 150, 100), Err(ReplayError::Full));
        assert_eq!(cache.admit("one", 150, 100), Err(ReplayError::Replayed));
        // Once "two" expires there is room again; "one" is still remembered.
        assert_eq!(cache.admit("three", 150, 120), Ok(()));
        assert_eq!(cache.admit("one", 150, 121), Err(ReplayError::Replayed));
        assert_eq!(cache.len(), 2);
    }

    #[test]
    fn a_poisoned_lock_keeps_working() {
        let cache = std::sync::Arc::new(NonceCache::new(2));
        let clone = cache.clone();
        let _ = std::thread::spawn(move || {
            let _guard = clone.inner.lock();
            #[allow(clippy::panic)]
            {
                panic!("poison the lock");
            }
        })
        .join();
        assert_eq!(cache.admit("after", 10, 1), Ok(()));
        assert_eq!(cache.len(), 1);
    }
}
