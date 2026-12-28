//! Object storage for rudix-docproc.
//!
//! [`ObjectStore`] is the storage port; [`S3Store`] talks to SeaweedFS or any S3 store with the service's own
//! credentials (limited to the documents bucket), and [`MemoryStore`] backs tests. Operations
//! never use a store directly: they get a [`ScopedStore`] that refuses every key outside the
//! prefix signed into the request token and every object larger than the file limit.

use std::collections::HashMap;
use std::fmt;
use std::future::Future;
use std::pin::Pin;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use docproc_core::scope::{key_within_prefix, ScopeError};
use s3::creds::Credentials;
use s3::error::S3Error;
use s3::region::Region;
use s3::Bucket;
use thiserror::Error;
use tokio::io::AsyncReadExt;

/// A boxed, sendable future (object-safe async trait methods without extra crates).
pub type BoxFuture<'a, T> = Pin<Box<dyn Future<Output = T> + Send + 'a>>;

/// Storage failures. No variant carries an object key, a body, or a provider message.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Error)]
pub enum StorageError {
    /// The object does not exist.
    #[error("object not found")]
    NotFound,
    /// The object is larger than the allowed size.
    #[error("object too large")]
    TooLarge,
    /// The key is outside the scoped prefix or not canonical.
    #[error("object key out of scope")]
    OutOfScope(ScopeError),
    /// Storage could not be reached, refused the credentials, or failed.
    #[error("object storage unavailable")]
    Unavailable,
}

/// The storage port.
pub trait ObjectStore: Send + Sync + fmt::Debug {
    /// Reads `key`, refusing objects larger than `max_bytes`.
    fn get<'a>(
        &'a self,
        key: &'a str,
        max_bytes: u64,
    ) -> BoxFuture<'a, Result<Vec<u8>, StorageError>>;
    /// Writes `body` to `key`.
    fn put<'a>(
        &'a self,
        key: &'a str,
        body: Vec<u8>,
        content_type: &'a str,
    ) -> BoxFuture<'a, Result<(), StorageError>>;
    /// Checks that storage is reachable and the credentials are accepted (`/ready`).
    fn check(&self) -> BoxFuture<'_, Result<(), StorageError>>;
}

/// S3 connection settings (`DOCPROC_S3_*`). `Debug` never prints the secret key.
#[derive(Clone)]
pub struct S3Config {
    /// Endpoint URL, for example `http://seaweedfs:8333`.
    pub endpoint: String,
    /// Region name; SeaweedFS and MinIO accept any (default `us-east-1`).
    pub region: String,
    /// The documents bucket.
    pub bucket: String,
    /// Access key of the service's own, bucket-limited credentials.
    pub access_key: String,
    /// Secret key of those credentials.
    pub secret_key: String,
    /// Path-style addressing (SeaweedFS, MinIO); virtual-host style when false.
    pub path_style: bool,
    /// Timeout of one storage request.
    pub request_timeout: Duration,
}

impl fmt::Debug for S3Config {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("S3Config")
            .field("endpoint", &self.endpoint)
            .field("region", &self.region)
            .field("bucket", &self.bucket)
            .field("access_key", &"<redacted>")
            .field("secret_key", &"<redacted>")
            .field("path_style", &self.path_style)
            .field("request_timeout", &self.request_timeout)
            .finish()
    }
}

/// The key `/ready` probes with a HEAD request: `200` or `404` both prove reachability and
/// accepted credentials. Nothing is ever written there.
pub const READINESS_PROBE_KEY: &str = "docproc-readiness-probe";

/// S3 store (SeaweedFS, MinIO, AWS).
#[derive(Debug)]
pub struct S3Store {
    bucket: Box<Bucket>,
}

fn map_s3_error(error: &S3Error) -> StorageError {
    match error {
        S3Error::HttpFailWithBody(404, _) => StorageError::NotFound,
        _ => StorageError::Unavailable,
    }
}

impl S3Store {
    /// Builds the client. The S3 library's own retries are disabled: the backend client
    /// (R15-03) owns retries and backoff, so a failure surfaces at once.
    pub fn new(config: &S3Config) -> Result<S3Store, StorageError> {
        s3::set_retries(0);
        let credentials = Credentials::new(
            Some(&config.access_key),
            Some(&config.secret_key),
            None,
            None,
            None,
        )
        .map_err(|_| StorageError::Unavailable)?;
        let region = Region::Custom {
            region: config.region.clone(),
            endpoint: config.endpoint.clone(),
        };
        let bucket = Bucket::new(&config.bucket, region, credentials)
            .map_err(|_| StorageError::Unavailable)?;
        let bucket = bucket
            .with_request_timeout(config.request_timeout)
            .map_err(|_| StorageError::Unavailable)?;
        let bucket = if config.path_style {
            bucket.with_path_style()
        } else {
            bucket
        };
        Ok(S3Store { bucket })
    }
}

impl ObjectStore for S3Store {
    fn get<'a>(
        &'a self,
        key: &'a str,
        max_bytes: u64,
    ) -> BoxFuture<'a, Result<Vec<u8>, StorageError>> {
        Box::pin(async move {
            let (head, _) = self
                .bucket
                .head_object(key)
                .await
                .map_err(|error| map_s3_error(&error))?;
            let declared = head.content_length.unwrap_or(0);
            if u64::try_from(declared).unwrap_or(u64::MAX) > max_bytes {
                return Err(StorageError::TooLarge);
            }
            // The object can be replaced between HEAD and GET, so the body is streamed and
            // reading stops one byte past the limit: an oversized body is never buffered.
            let stream = self
                .bucket
                .get_object_stream(key)
                .await
                .map_err(|error| map_s3_error(&error))?;
            let mut body = Vec::new();
            stream
                .take(max_bytes.saturating_add(1))
                .read_to_end(&mut body)
                .await
                .map_err(|_| StorageError::Unavailable)?;
            if body.len() as u64 > max_bytes {
                return Err(StorageError::TooLarge);
            }
            Ok(body)
        })
    }

    fn put<'a>(
        &'a self,
        key: &'a str,
        body: Vec<u8>,
        content_type: &'a str,
    ) -> BoxFuture<'a, Result<(), StorageError>> {
        Box::pin(async move {
            self.bucket
                .put_object_with_content_type(key, &body, content_type)
                .await
                .map(|_| ())
                .map_err(|error| map_s3_error(&error))
        })
    }

    fn check(&self) -> BoxFuture<'_, Result<(), StorageError>> {
        Box::pin(async move {
            match self.bucket.head_object(READINESS_PROBE_KEY).await {
                Ok(_) => Ok(()),
                Err(error) => match map_s3_error(&error) {
                    StorageError::NotFound => Ok(()),
                    other => Err(other),
                },
            }
        })
    }
}

/// In-memory store for tests and local runs without object storage.
#[derive(Debug, Default)]
pub struct MemoryStore {
    objects: Mutex<HashMap<String, Vec<u8>>>,
    unavailable: std::sync::atomic::AtomicBool,
}

impl MemoryStore {
    /// An empty, available store.
    pub fn new() -> MemoryStore {
        MemoryStore::default()
    }

    /// Adds or replaces an object.
    pub fn insert(&self, key: &str, body: &[u8]) {
        if let Ok(mut objects) = self.objects.lock() {
            objects.insert(key.to_string(), body.to_vec());
        }
    }

    /// Returns a copy of an object, if present.
    pub fn object(&self, key: &str) -> Option<Vec<u8>> {
        self.objects
            .lock()
            .ok()
            .and_then(|objects| objects.get(key).cloned())
    }

    /// Makes every call fail with [`StorageError::Unavailable`] (or succeed again).
    pub fn set_unavailable(&self, unavailable: bool) {
        self.unavailable
            .store(unavailable, std::sync::atomic::Ordering::SeqCst);
    }

    fn available(&self) -> Result<(), StorageError> {
        if self.unavailable.load(std::sync::atomic::Ordering::SeqCst) {
            Err(StorageError::Unavailable)
        } else {
            Ok(())
        }
    }
}

impl ObjectStore for MemoryStore {
    fn get<'a>(
        &'a self,
        key: &'a str,
        max_bytes: u64,
    ) -> BoxFuture<'a, Result<Vec<u8>, StorageError>> {
        Box::pin(async move {
            self.available()?;
            let body = self.object(key).ok_or(StorageError::NotFound)?;
            if body.len() as u64 > max_bytes {
                return Err(StorageError::TooLarge);
            }
            Ok(body)
        })
    }

    fn put<'a>(
        &'a self,
        key: &'a str,
        body: Vec<u8>,
        _content_type: &'a str,
    ) -> BoxFuture<'a, Result<(), StorageError>> {
        Box::pin(async move {
            self.available()?;
            self.insert(key, &body);
            Ok(())
        })
    }

    fn check(&self) -> BoxFuture<'_, Result<(), StorageError>> {
        Box::pin(async move { self.available() })
    }
}

/// A store limited to one signed prefix and one maximum object size.
#[derive(Clone, Debug)]
pub struct ScopedStore {
    inner: Arc<dyn ObjectStore>,
    prefix: String,
    max_bytes: u64,
}

impl ScopedStore {
    /// Scopes `inner` to `prefix` (already validated against the organization by the API).
    pub fn new(inner: Arc<dyn ObjectStore>, prefix: &str, max_bytes: u64) -> ScopedStore {
        ScopedStore {
            inner,
            prefix: prefix.to_string(),
            max_bytes,
        }
    }

    /// The signed prefix.
    pub fn prefix(&self) -> &str {
        &self.prefix
    }

    /// Reads `key` if it sits under the prefix and within the size limit.
    pub async fn get(&self, key: &str) -> Result<Vec<u8>, StorageError> {
        key_within_prefix(key, &self.prefix).map_err(StorageError::OutOfScope)?;
        self.inner.get(key, self.max_bytes).await
    }

    /// Writes `key` if it sits under the prefix.
    pub async fn put(
        &self,
        key: &str,
        body: Vec<u8>,
        content_type: &str,
    ) -> Result<(), StorageError> {
        key_within_prefix(key, &self.prefix).map_err(StorageError::OutOfScope)?;
        self.inner.put(key, body, content_type).await
    }
}

#[cfg(test)]
mod tests;
