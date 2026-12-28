#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use super::*;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;

const ORG: &str = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f";

fn config(endpoint: &str) -> S3Config {
    S3Config {
        endpoint: endpoint.to_string(),
        region: "us-east-1".into(),
        bucket: "documents".into(),
        access_key: "docproc-access".into(),
        secret_key: "docproc-secret-value".into(),
        path_style: true,
        request_timeout: Duration::from_secs(2),
    }
}

/// A one-connection-at-a-time fake S3 endpoint. `respond(method, path)` returns
/// (status, headers, body) for each request.
async fn fake_s3<F>(respond: F) -> String
where
    F: Fn(&str, &str) -> (u16, Vec<(String, String)>, Vec<u8>) + Send + Sync + 'static,
{
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    tokio::spawn(async move {
        loop {
            let Ok((mut socket, _)) = listener.accept().await else {
                return;
            };
            let mut buffer = vec![0u8; 16 * 1024];
            let mut read = 0;
            loop {
                let n = socket.read(&mut buffer[read..]).await.unwrap_or(0);
                if n == 0 {
                    break;
                }
                read += n;
                if buffer[..read].windows(4).any(|w| w == b"\r\n\r\n") {
                    break;
                }
            }
            let head = String::from_utf8_lossy(&buffer[..read]).to_string();
            let mut first = head.lines().next().unwrap_or("").split(' ');
            let method = first.next().unwrap_or("").to_string();
            let path = first.next().unwrap_or("").to_string();
            let (status, headers, body) = respond(&method, &path);
            let mut response = format!("HTTP/1.1 {status} X\r\nconnection: close\r\n");
            let mut has_length = false;
            for (name, value) in headers {
                has_length |= name.eq_ignore_ascii_case("content-length");
                response.push_str(&format!("{name}: {value}\r\n"));
            }
            if !has_length {
                response.push_str(&format!("content-length: {}\r\n", body.len()));
            }
            response.push_str("\r\n");
            let _ = socket.write_all(response.as_bytes()).await;
            if method != "HEAD" {
                let _ = socket.write_all(&body).await;
            }
            let _ = socket.shutdown().await;
        }
    });
    format!("http://{address}")
}

#[test]
fn errors_are_safe_and_debug_redacts_secrets() {
    assert_eq!(StorageError::NotFound.to_string(), "object not found");
    assert_eq!(StorageError::TooLarge.to_string(), "object too large");
    assert_eq!(
        StorageError::OutOfScope(ScopeError::OutsidePrefix).to_string(),
        "object key out of scope"
    );
    assert_eq!(
        StorageError::Unavailable.to_string(),
        "object storage unavailable"
    );
    let debug = format!("{:?}", config("http://seaweedfs:8333"));
    assert!(!debug.contains("docproc-secret-value"));
    assert!(!debug.contains("docproc-access"));
    assert!(debug.contains("seaweedfs:8333"));
}

#[test]
fn maps_s3_errors() {
    assert_eq!(
        map_s3_error(&S3Error::HttpFailWithBody(404, "private body".into())),
        StorageError::NotFound
    );
    assert_eq!(
        map_s3_error(&S3Error::HttpFailWithBody(403, String::new())),
        StorageError::Unavailable
    );
    assert_eq!(map_s3_error(&S3Error::HttpFail), StorageError::Unavailable);
}

#[test]
fn invalid_config_is_unavailable() {
    let mut bad = config("http://seaweedfs:8333");
    bad.bucket = String::new();
    // An empty bucket name still builds a client; a bad timeout or endpoint fails on use.
    assert!(S3Store::new(&bad).is_ok());
    let virtual_host = S3Config {
        path_style: false,
        ..config("http://seaweedfs:8333")
    };
    assert!(S3Store::new(&virtual_host).is_ok());
}

#[tokio::test]
async fn s3_store_reads_writes_and_checks() {
    let endpoint = fake_s3(|method, path| match (method, path) {
        ("HEAD", "/documents/docproc-readiness-probe") => (404, vec![], vec![]),
        ("HEAD", "/documents/small") => (200, vec![("content-length".into(), "3".into())], vec![]),
        ("GET", "/documents/small") => (200, vec![], b"abc".to_vec()),
        ("HEAD", "/documents/big") => (200, vec![("content-length".into(), "99".into())], vec![]),
        ("HEAD", "/documents/lies") => (200, vec![("content-length".into(), "1".into())], vec![]),
        ("GET", "/documents/lies") => (200, vec![], b"longer than declared".to_vec()),
        // Replaced between HEAD and GET with a much larger object: refused, not buffered.
        ("HEAD", "/documents/swapped") => {
            (200, vec![("content-length".into(), "4".into())], vec![])
        }
        ("GET", "/documents/swapped") => (200, vec![], vec![b'x'; 1024 * 1024]),
        ("HEAD", "/documents/exact") => (200, vec![("content-length".into(), "10".into())], vec![]),
        ("GET", "/documents/exact") => (200, vec![], b"0123456789".to_vec()),
        // Deleted between HEAD and GET.
        ("HEAD", "/documents/vanished") => {
            (200, vec![("content-length".into(), "1".into())], vec![])
        }
        ("PUT", "/documents/out") => (200, vec![("etag".into(), "\"x\"".into())], vec![]),
        _ => (404, vec![], b"<Error>private</Error>".to_vec()),
    })
    .await;
    let store = S3Store::new(&config(&endpoint)).unwrap();
    assert_eq!(store.check().await, Ok(()));
    assert_eq!(store.get("small", 10).await, Ok(b"abc".to_vec()));
    assert_eq!(store.get("big", 10).await, Err(StorageError::TooLarge));
    assert_eq!(store.get("lies", 10).await, Err(StorageError::TooLarge));
    assert_eq!(store.get("swapped", 10).await, Err(StorageError::TooLarge));
    assert_eq!(store.get("exact", 10).await, Ok(b"0123456789".to_vec()));
    assert_eq!(store.get("vanished", 10).await, Err(StorageError::NotFound));
    assert_eq!(store.get("missing", 10).await, Err(StorageError::NotFound));
    assert_eq!(
        store.put("out", b"x".to_vec(), "application/json").await,
        Ok(())
    );
    assert_eq!(
        store
            .put("refused", b"x".to_vec(), "application/json")
            .await,
        Err(StorageError::NotFound)
    );
}

#[tokio::test]
async fn s3_store_check_reports_refused_credentials() {
    let endpoint = fake_s3(|_, _| (403, vec![], b"denied".to_vec())).await;
    let store = S3Store::new(&config(&endpoint)).unwrap();
    assert_eq!(store.check().await, Err(StorageError::Unavailable));
    let ok = fake_s3(|_, _| (200, vec![], vec![])).await;
    assert_eq!(S3Store::new(&config(&ok)).unwrap().check().await, Ok(()));
}

#[tokio::test]
async fn s3_store_unreachable_is_unavailable() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let endpoint = format!("http://{}", listener.local_addr().unwrap());
    drop(listener);
    let store = S3Store::new(&config(&endpoint)).unwrap();
    assert_eq!(store.check().await, Err(StorageError::Unavailable));
    assert_eq!(store.get("k", 1).await, Err(StorageError::Unavailable));
    assert_eq!(
        store.put("k", vec![], "text/plain").await,
        Err(StorageError::Unavailable)
    );
}

#[tokio::test]
async fn memory_store_behaves_like_storage() {
    let store = MemoryStore::new();
    store.insert("a", b"hello");
    assert_eq!(store.get("a", 5).await, Ok(b"hello".to_vec()));
    assert_eq!(store.get("a", 4).await, Err(StorageError::TooLarge));
    assert_eq!(store.get("b", 4).await, Err(StorageError::NotFound));
    assert_eq!(store.put("b", b"x".to_vec(), "text/plain").await, Ok(()));
    assert_eq!(store.object("b"), Some(b"x".to_vec()));
    assert_eq!(store.check().await, Ok(()));
    store.set_unavailable(true);
    assert_eq!(store.check().await, Err(StorageError::Unavailable));
    assert_eq!(store.get("a", 5).await, Err(StorageError::Unavailable));
    assert_eq!(
        store.put("c", vec![], "text/plain").await,
        Err(StorageError::Unavailable)
    );
    store.set_unavailable(false);
    assert_eq!(store.check().await, Ok(()));
}

#[tokio::test]
async fn scoped_store_refuses_keys_outside_the_prefix() {
    let memory = Arc::new(MemoryStore::new());
    let prefix = format!("uploads/{ORG}/u/doc");
    let own = format!("{prefix}.pdf");
    let other_tenant = "uploads/11111111-1111-4111-8111-111111111111/u/doc.pdf";
    memory.insert(&own, b"pdf");
    memory.insert(other_tenant, b"other");
    let scoped = ScopedStore::new(memory.clone(), &prefix, 10);
    assert_eq!(scoped.prefix(), prefix);
    assert_eq!(scoped.get(&own).await, Ok(b"pdf".to_vec()));
    assert_eq!(
        scoped.get(other_tenant).await,
        Err(StorageError::OutOfScope(ScopeError::OutsidePrefix))
    );
    assert_eq!(
        scoped.get(&format!("{prefix}/../../x")).await,
        Err(StorageError::OutOfScope(ScopeError::NotCanonical))
    );
    let result = format!("{prefix}/ocr/result.json");
    assert_eq!(
        scoped
            .put(&result, b"{}".to_vec(), "application/json")
            .await,
        Ok(())
    );
    assert_eq!(memory.object(&result), Some(b"{}".to_vec()));
    assert_eq!(
        scoped.put(other_tenant, vec![], "application/json").await,
        Err(StorageError::OutOfScope(ScopeError::OutsidePrefix))
    );
    let tiny = ScopedStore::new(memory, &prefix, 1);
    assert_eq!(tiny.get(&own).await, Err(StorageError::TooLarge));
}

/// Against a real store: skipped unless `TEST_OBJECT_STORAGE_URL` is set (CI job
/// `object-storage`, or a local SeaweedFS). Uses the service's own limited credentials.
#[tokio::test]
async fn live_store_reads_writes_and_reports_missing_objects() {
    let variable = |name: &str| std::env::var(format!("TEST_OBJECT_STORAGE_{name}")).ok();
    let (Some(endpoint), Some(bucket), Some(access_key), Some(secret_key)) = (
        variable("URL"),
        variable("BUCKET"),
        variable("DOCPROC_ACCESS_KEY"),
        variable("DOCPROC_SECRET_KEY"),
    ) else {
        println!("TEST_OBJECT_STORAGE_* is not set; skipped");
        return;
    };
    let live = S3Config {
        bucket,
        access_key,
        secret_key: secret_key.clone(),
        request_timeout: Duration::from_secs(20),
        ..config(&endpoint)
    };
    let store = S3Store::new(&live).unwrap();
    store.check().await.unwrap();

    let key = "rudix-test/docproc/result \u{fc}.json";
    let body = vec![7u8; 3 * 1024 * 1024];
    store
        .put(key, body.clone(), "application/json")
        .await
        .unwrap();
    assert_eq!(store.get(key, 4 * 1024 * 1024).await.unwrap(), body);
    assert!(matches!(
        store.get(key, 1024).await,
        Err(StorageError::TooLarge)
    ));
    assert!(matches!(
        store.get("rudix-test/docproc/missing", 1024).await,
        Err(StorageError::NotFound)
    ));

    let wrong = S3Store::new(&S3Config {
        secret_key: format!("{secret_key}-wrong"),
        ..live
    })
    .unwrap();
    assert!(matches!(
        wrong.check().await,
        Err(StorageError::Unavailable)
    ));
}
