use super::*;
use serde_json::json;

const PREFIX: &str = "uploads/org/user/doc";

fn installed() -> Vec<String> {
    ["eng", "deu", "spa", "fra", "chi_sim"]
        .into_iter()
        .map(String::from)
        .collect()
}

fn options(value: Value) -> Map<String, Value> {
    value.as_object().cloned().unwrap_or_default()
}

fn base() -> Value {
    json!({
        "pages": [1, 3, 2],
        "languages": "eng+deu",
        "dpi": 300,
        "max_pages": 100,
        "page_timeout_ms": 60_000,
        "result_key": format!("{PREFIX}/docproc/base/ocr-rust.json"),
    })
}

fn parse(value: Value) -> Result<OcrOptions, OcrOptionError> {
    OcrOptions::parse(&options(value), &Limits::default(), &installed(), PREFIX)
}

fn with(name: &str, value: Value) -> Result<OcrOptions, OcrOptionError> {
    let mut body = base();
    body[name] = value;
    parse(body)
}

#[test]
fn parses_the_backend_options_and_applies_limits() {
    let Ok(parsed) = parse(base()) else {
        unreachable!("valid options refused");
    };
    assert_eq!(parsed.pages, vec![1, 3, 2]);
    assert_eq!(parsed.languages, vec!["eng", "deu"]);
    assert_eq!(parsed.tesseract_languages(), "eng+deu");
    assert_eq!(parsed.dpi, 300);
    assert_eq!(parsed.max_pages, 100);
    // The service limit (30 s) wins over the requested 60 s.
    assert_eq!(parsed.page_timeout_ms, 30_000);
    assert_eq!(parsed.digest().len(), 16);
}

#[test]
fn defaults_and_page_cut() {
    let body = json!({
        "pages": [5, 4, 3, 2, 1],
        "languages": " eng , eng+chi_sim ",
        "max_pages": 2,
        "result_key": format!("{PREFIX}/docproc/v/x.json"),
    });
    let Ok(parsed) = parse(body) else {
        unreachable!("valid options refused");
    };
    assert_eq!(parsed.requested_pages, vec![5, 4, 3, 2, 1]);
    assert_eq!(parsed.pages, vec![5, 4]);
    assert_eq!(parsed.languages, vec!["eng", "chi_sim"]);
    assert_eq!(parsed.dpi, DEFAULT_DPI);
    assert_eq!(parsed.page_timeout_ms, Limits::default().page_timeout_ms);
    let big = with("max_pages", json!(u64::MAX));
    assert_eq!(big.map(|o| o.max_pages).ok(), Some(100));
    let empty = with("pages", json!([]));
    assert_eq!(empty.map(|o| o.pages).ok(), Some(vec![]));
}

#[test]
fn digest_changes_with_the_request() {
    let a = parse(base()).map(|o| o.digest()).ok();
    let b = with("dpi", json!(200)).map(|o| o.digest()).ok();
    let c = with("result_key", json!(format!("{PREFIX}/docproc/other.json")))
        .map(|o| o.digest())
        .ok();
    assert_ne!(a, b);
    assert_eq!(a, c);
}

#[test]
fn refuses_each_bad_option_by_name() {
    let cases: Vec<(&str, Value, OcrOptionError)> = vec![
        ("pages", json!("1,2"), OcrOptionError::Pages),
        ("pages", json!([0]), OcrOptionError::Pages),
        ("pages", json!([-1]), OcrOptionError::Pages),
        ("pages", json!([MAX_PAGE_NUMBER + 1]), OcrOptionError::Pages),
        (
            "pages",
            json!(vec![1; MAX_LISTED_PAGES + 1]),
            OcrOptionError::Pages,
        ),
        ("languages", json!(["eng"]), OcrOptionError::Languages),
        ("languages", json!(""), OcrOptionError::Languages),
        ("languages", json!("+,"), OcrOptionError::Languages),
        ("languages", json!("ita"), OcrOptionError::Languages),
        ("languages", json!("../etc"), OcrOptionError::Languages),
        ("languages", json!("ENG"), OcrOptionError::Languages),
        ("dpi", json!(71), OcrOptionError::Dpi),
        ("dpi", json!(601), OcrOptionError::Dpi),
        ("dpi", json!("300"), OcrOptionError::Dpi),
        ("max_pages", json!(0), OcrOptionError::MaxPages),
        ("page_timeout_ms", json!(-5), OcrOptionError::PageTimeout),
        ("result_key", json!(7), OcrOptionError::ResultKey),
        (
            "result_key",
            json!(format!("{PREFIX}.pdf")),
            OcrOptionError::ResultKey,
        ),
        (
            "result_key",
            json!(format!("{PREFIX}/docproc/")),
            OcrOptionError::ResultKey,
        ),
        (
            "result_key",
            json!(format!("{PREFIX}/docproc/x.txt")),
            OcrOptionError::ResultKey,
        ),
        (
            "result_key",
            json!("uploads/other/docproc/x.json"),
            OcrOptionError::ResultKey,
        ),
        ("text", json!("secret"), OcrOptionError::Unknown),
    ];
    for (name, value, expected) in cases {
        assert_eq!(with(name, value).err(), Some(expected), "{name}");
    }
    let mut missing = base();
    if let Some(map) = missing.as_object_mut() {
        map.remove("pages");
    }
    assert_eq!(parse(missing).err(), Some(OcrOptionError::Pages));
    let too_many = "eng+deu+spa+fra+chi_sim";
    let many_installed: Vec<String> = [
        "eng", "deu", "spa", "fra", "chi_sim", "ara", "fas", "ita", "nld",
    ]
    .into_iter()
    .map(String::from)
    .collect();
    assert!(parse_languages(too_many, &many_installed).is_ok());
    assert_eq!(
        parse_languages("eng+deu+spa+fra+chi_sim+ara+fas+ita+nld", &many_installed).err(),
        Some(OcrOptionError::Languages)
    );
}

#[test]
fn field_names_are_safe() {
    for (error, field) in [
        (OcrOptionError::Unknown, "options"),
        (OcrOptionError::Pages, "options.pages"),
        (OcrOptionError::Languages, "options.languages"),
        (OcrOptionError::Dpi, "options.dpi"),
        (OcrOptionError::MaxPages, "options.max_pages"),
        (OcrOptionError::PageTimeout, "options.page_timeout_ms"),
        (OcrOptionError::ResultKey, "options.result_key"),
    ] {
        assert_eq!(error.field(), field);
    }
}

#[test]
fn installed_languages_parse() {
    assert_eq!(
        parse_installed_languages("eng, deu,eng,,chi_sim"),
        Some(vec!["eng".into(), "deu".into(), "chi_sim".into()])
    );
    assert_eq!(parse_installed_languages(" , "), None);
    assert_eq!(parse_installed_languages("eng,EN"), None);
    assert_eq!(parse_installed_languages("eng_x"), None);
}

#[test]
fn raster_size_matches_mupdf_pixmaps() {
    assert_eq!(raster_size(612.0, 792.0, 300), (2550, 3300));
    assert_eq!(raster_size(595.0, 842.0, 300), (2480, 3509));
    assert_eq!(raster_size(612.0, 792.0, 72), (612, 792));
    assert_eq!(raster_size(0.0, f32::NAN, 300), (1, 1));
    assert_eq!(raster_size(-612.0, 1.0e30, 300), (2550, u32::MAX));
    assert_eq!(hex(&[0, 255, 16]), "00ff10");
}
