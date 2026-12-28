//! The environment of a worker process: an allowlist built from the parsed settings, never
//! a copy of the service's environment. Secrets (`DOCPROC_SHARED_SECRET*`, the storage
//! credentials) are never passed: the worker touches neither tokens nor storage.

use docproc_telemetry::LogFormat;

use crate::config::Config;

/// Variables passed through from the service's own environment when set: Tesseract's
/// thread and data settings, neither of them secret.
pub const PASSTHROUGH: [&str; 2] = ["OMP_THREAD_LIMIT", "TESSDATA_PREFIX"];

fn log_format(format: LogFormat) -> &'static str {
    match format {
        LogFormat::Json => "json",
        LogFormat::Text => "text",
    }
}

/// The worker's variables, from the settings and `lookup` (the process environment).
pub fn child_env<F: Fn(&str) -> Option<String>>(
    config: &Config,
    lookup: &F,
) -> Vec<(String, String)> {
    let mut env = vec![
        (
            "DOCPROC_LOG_FORMAT".to_string(),
            log_format(config.log_format).to_string(),
        ),
        ("DOCPROC_LOG_LEVEL".to_string(), config.log_level.clone()),
        (
            "DOCPROC_OCR_THREADS".to_string(),
            config.ocr.threads.to_string(),
        ),
        (
            "DOCPROC_EXTRACT_THREADS".to_string(),
            config.extract_threads.to_string(),
        ),
        (
            "DOCPROC_MAX_FILE_BYTES".to_string(),
            config.limits.max_file_bytes.to_string(),
        ),
    ];
    if let Some(library) = &config.ocr.pdfium_library {
        env.push((
            "DOCPROC_PDFIUM_LIBRARY".to_string(),
            library.to_string_lossy().into_owned(),
        ));
    }
    if let Some(prefix) = &config.ocr.tessdata_prefix {
        env.push(("DOCPROC_TESSDATA_PREFIX".to_string(), prefix.clone()));
    }
    for name in PASSTHROUGH {
        if let Some(value) = lookup(name) {
            env.push((name.to_string(), value));
        }
    }
    env
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    const SECRET: &str = "0123456789abcdef0123456789abcdef";
    const S3_SECRET: &str = "docproc-secret-key-value";

    fn config() -> Config {
        let env: HashMap<&str, String> = [
            ("DOCPROC_SHARED_SECRET", SECRET),
            ("DOCPROC_SHARED_SECRET_PREVIOUS", "f".repeat(40).as_str()),
            ("DOCPROC_S3_ENDPOINT", "http://seaweedfs:8333"),
            ("DOCPROC_S3_BUCKET", "documents"),
            ("DOCPROC_S3_ACCESS_KEY", "docproc-access"),
            ("DOCPROC_S3_SECRET_KEY", S3_SECRET),
            ("DOCPROC_PDFIUM_LIBRARY", "/opt/pdfium/lib/libpdfium.so"),
            ("DOCPROC_TESSDATA_PREFIX", "/usr/share/tessdata"),
            ("DOCPROC_OCR_THREADS", "3"),
            ("DOCPROC_EXTRACT_THREADS", "5"),
            ("DOCPROC_LOG_FORMAT", "text"),
        ]
        .into_iter()
        .map(|(k, v)| (k, v.to_string()))
        .collect();
        match Config::from_lookup(&|name: &str| env.get(name).cloned()) {
            Ok(config) => config,
            Err(error) => unreachable!("config refused: {error}"),
        }
    }

    #[test]
    fn the_worker_gets_only_the_allowlist() {
        let parent: HashMap<&str, &str> = HashMap::from([
            ("OMP_THREAD_LIMIT", "1"),
            ("DOCPROC_SHARED_SECRET", SECRET),
            ("AWS_SECRET_ACCESS_KEY", "aws"),
        ]);
        let env = child_env(&config(), &|name: &str| {
            parent.get(name).map(|v| v.to_string())
        });
        let map: HashMap<&str, &str> = env.iter().map(|(k, v)| (k.as_str(), v.as_str())).collect();
        assert_eq!(map.len(), env.len(), "no duplicate names");
        let mut names: Vec<&str> = map.keys().copied().collect();
        names.sort_unstable();
        assert_eq!(
            names,
            vec![
                "DOCPROC_EXTRACT_THREADS",
                "DOCPROC_LOG_FORMAT",
                "DOCPROC_LOG_LEVEL",
                "DOCPROC_MAX_FILE_BYTES",
                "DOCPROC_OCR_THREADS",
                "DOCPROC_PDFIUM_LIBRARY",
                "DOCPROC_TESSDATA_PREFIX",
                "OMP_THREAD_LIMIT",
            ]
        );
        assert_eq!(map["DOCPROC_LOG_FORMAT"], "text");
        assert_eq!(map["DOCPROC_OCR_THREADS"], "3");
        assert_eq!(map["DOCPROC_EXTRACT_THREADS"], "5");
        assert_eq!(map["DOCPROC_MAX_FILE_BYTES"], "26214400");
        for (name, value) in &env {
            assert!(!name.contains("SECRET") && !name.contains("S3_"), "{name}");
            for secret in [SECRET, S3_SECRET, "docproc-access", "aws"] {
                assert!(!value.contains(secret), "{name}");
            }
        }
    }

    #[test]
    fn unset_optional_settings_are_left_out() {
        let mut config = config();
        config.ocr.pdfium_library = None;
        config.ocr.tessdata_prefix = None;
        config.log_format = LogFormat::Json;
        let env = child_env(&config, &|_: &str| None);
        let names: Vec<&str> = env.iter().map(|(k, _)| k.as_str()).collect();
        assert_eq!(names.len(), 5);
        assert!(!names.contains(&"DOCPROC_PDFIUM_LIBRARY"));
        assert!(env.contains(&("DOCPROC_LOG_FORMAT".into(), "json".into())));
    }
}
