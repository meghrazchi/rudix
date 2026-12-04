//! The fuzz target bodies. Each returns nothing: the only failure is a panic, a hang, or an
//! unbounded allocation, which the fuzzer reports.

use std::path::Path;
use std::sync::atomic::AtomicBool;
use std::sync::Arc;

use docproc_core::extract::geometry::{Glyph, PathItem, PathShape, Point, Rect};
use docproc_core::extract::{
    analyze_page, ExtractDocument, ExtractOptions, PageGeometry, PageOptions,
};
use docproc_core::ocr::{OcrDocument, OcrOptions};
use docproc_core::token::{authorize, sign, verify, Claims, TokenPolicy};
use docproc_core::{JobRequest, Limits, ValidatedRequest};
use docproc_ocr::{PdfiumRasterizer, Rasterizer};
use docproc_pdf::{bind_pdfium, ExtractEngine, ExtractJob, Pdfium, PdfiumSource};
use docproc_text::chunk::options::parse as parse_chunk_options;
use docproc_text::{
    chunk_pages, normalize_scan, ChunkDocument, InputPage, ScanDocument, ScanOptions, TextInput,
};
use serde_json::{json, Map, Value};

/// The signing secret of the token target.
pub const SECRET: &[u8] = b"fuzz-secret-fuzz-secret-fuzz-sec";
/// The clock of the token target.
pub const NOW: u64 = 1_700_000_050;
/// The organization of the fixed request.
pub const ORG: &str = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f";
/// The document of the fixed request.
pub const DOC: &str = "5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c";
/// The object prefix of the fixed request.
pub const PREFIX: &str =
    "uploads/0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f/u/5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c";
/// Raw text beyond this many bytes is cut before the text stages (the service bounds staged
/// inputs by `DOCPROC_MAX_FILE_BYTES` and the job memory budget; fuzz inputs stay small so
/// the fuzzer keeps its speed).
pub const MAX_TEXT_BYTES: usize = 64 * 1024;
/// The chunking strategies the service runs (R15-06).
pub const STRATEGIES: [&str; 6] = [
    "token_recursive",
    "token_fixed",
    "paragraph_recursive",
    "sentence_window",
    "page_aware",
    "heading_aware",
];

fn fixed_request() -> Option<ValidatedRequest> {
    let request: JobRequest = serde_json::from_value(json!({
        "request_id": "fuzz",
        "organization_id": ORG,
        "document_id": DOC,
        "object_key": format!("{PREFIX}.pdf"),
        "options": {},
    }))
    .ok()?;
    request.validate().ok()
}

/// Token parsing and checks. Mode byte even: the rest is a token string (format, base64,
/// and signature checks). Odd: the rest is the claims JSON, signed with [`SECRET`] (claims
/// parsing, lifetime, nonce, and scope checks).
pub fn token(data: &[u8]) {
    let Some((&mode, rest)) = data.split_first() else {
        return;
    };
    let token = if mode % 2 == 0 {
        String::from_utf8_lossy(rest).into_owned()
    } else {
        let Ok(claims) = serde_json::from_slice::<Claims>(rest) else {
            return;
        };
        let Ok(token) = sign(&claims, SECRET) else {
            return;
        };
        token
    };
    let policy = TokenPolicy {
        now: NOW,
        max_ttl_seconds: 300,
        clock_skew_seconds: 30,
    };
    if let (Ok(claims), Some(request)) = (verify(&token, &[SECRET], policy), fixed_request()) {
        let _ = authorize(&claims, claims.op, &request);
    }
}

fn parse_every_option_set(options: &Map<String, Value>, prefix: &str) {
    let limits = Limits::default();
    let installed = vec!["eng".to_string(), "deu".to_string()];
    let _ = OcrOptions::parse(options, &limits, &installed, prefix).map(|o| o.digest());
    let _ = ExtractOptions::parse(options, &limits, prefix).map(|o| o.digest());
    let _ = parse_chunk_options(options, prefix).map(|(o, _)| o.digest());
    let _ = ScanOptions::parse(options, prefix).map(|(o, _)| o.digest());
}

/// Request parsing. Mode byte % 3: 0, the rest is a job request (validated, then its options
/// parsed for every operation under the request's own prefix); 1, the rest is an options
/// object for the fixed prefix; 2, the rest is a stored result read back by every operation
/// (the idempotent reuse path), whose manifest is then built.
pub fn request(data: &[u8]) {
    let Some((&mode, rest)) = data.split_first() else {
        return;
    };
    match mode % 3 {
        0 => {
            let Ok(request) = serde_json::from_slice::<JobRequest>(rest) else {
                return;
            };
            let Ok(request) = request.validate() else {
                return;
            };
            let prefix = format!(
                "uploads/{}/fuzz/{}",
                request.organization_id, request.document_id
            );
            parse_every_option_set(&request.options, &prefix);
        }
        1 => {
            if let Ok(options) = serde_json::from_slice::<Map<String, Value>>(rest) {
                parse_every_option_set(&options, PREFIX);
            }
        }
        _ => {
            let key = format!("{PREFIX}/docproc/base/result.json");
            if let Some(document) = OcrDocument::from_bytes(rest) {
                let _ = document.manifest(&key, rest, true);
            }
            if let Some(document) = ExtractDocument::from_bytes(rest) {
                let _ = document.manifest(&key, rest, true);
            }
            if let Some(document) = ChunkDocument::from_bytes(rest) {
                let _ = document.manifest(&key, rest, true);
            }
            if let Some(document) = ScanDocument::from_bytes(rest) {
                let _ = document.manifest(&key, rest, true);
            }
        }
    }
}

/// The text stages: a staged input (or, when the bytes are not one, the bytes as one page of
/// text) through normalization, language, and DLP, then every chunking strategy.
pub fn text(data: &[u8]) {
    let pages = match TextInput::from_bytes(data) {
        Some(input) => input.pages,
        None => vec![InputPage {
            page_number: 1,
            text: String::from_utf8_lossy(&data[..data.len().min(MAX_TEXT_BYTES)]).into_owned(),
        }],
    };
    let _ = normalize_scan(
        &pages,
        ScanOptions {
            language: true,
            dlp: true,
        },
    );
    let size = 8 + data.first().map_or(0, |&b| usize::from(b % 64));
    for strategy in STRATEGIES {
        let options = json!({
            "strategy": strategy,
            "chunk_size_tokens": size,
            "chunk_overlap_tokens": size / 4,
            "min_tokens": 1,
            "encoding": "cl100k_base",
            "result_key": format!("{PREFIX}/docproc/base/chunk.json"),
        });
        let Some(map) = options.as_object() else {
            continue;
        };
        if let Ok((options, _)) = parse_chunk_options(map, PREFIX) {
            let _ = chunk_pages(&pages, &options);
        }
    }
}

/// Reads fixed-width fields from the input; zero once it is exhausted.
struct Fields<'a> {
    data: &'a [u8],
    at: usize,
}

impl Fields<'_> {
    fn byte(&mut self) -> u8 {
        let value = self.data.get(self.at).copied().unwrap_or(0);
        self.at += 1;
        value
    }

    fn left(&self) -> bool {
        self.at < self.data.len()
    }

    /// A coordinate in points, -4096 to 4096 in 1/8 steps.
    fn coord(&mut self) -> f64 {
        f64::from(i16::from_be_bytes([self.byte(), self.byte()])) / 8.0
    }

    fn point(&mut self) -> Point {
        Point {
            x: self.coord(),
            y: self.coord(),
        }
    }

    fn rect(&mut self) -> Rect {
        Rect::new(self.coord(), self.coord(), self.coord(), self.coord())
    }
}

/// The geometry the bytes describe: a header (width, height, rotation), then items: glyph
/// (`0`), line path (`1`), rectangle path (`2`), image (`3`).
pub fn geometry_of(data: &[u8]) -> PageGeometry {
    let mut fields = Fields { data, at: 0 };
    let mut geometry = PageGeometry {
        width: 50.0 + f64::from(fields.byte()) * 4.0,
        height: 50.0 + f64::from(fields.byte()) * 4.0,
        rotation: [0, 90, 180, 270][usize::from(fields.byte() % 4)],
        ..PageGeometry::default()
    };
    while fields.left() {
        match fields.byte() % 4 {
            0 => {
                let ch = char::from_u32(0x20 + u32::from(fields.byte())).unwrap_or(' ');
                let origin = fields.point();
                let advance = f64::from(fields.byte()) / 8.0;
                let size = 1.0 + f64::from(fields.byte()) / 8.0;
                geometry
                    .glyphs
                    .push(Glyph(ch, origin.x, origin.y, advance, size, 0.8, -0.2));
            }
            1 => {
                let (a, b) = (fields.point(), fields.point());
                let rect = Rect::new(a.x.min(b.x), a.y.min(b.y), a.x.max(b.x), a.y.max(b.y));
                geometry.paths.push(PathShape {
                    rect,
                    closed: false,
                    items: vec![PathItem::Line { a, b }],
                });
            }
            2 => {
                let r = fields.rect();
                geometry.paths.push(PathShape {
                    rect: r,
                    closed: true,
                    items: vec![PathItem::Rect { r }],
                });
            }
            _ => {
                let rect = fields.rect();
                geometry.images.push(Some(rect));
            }
        }
    }
    geometry
}

/// The page analysis (blocks, reading order, tables, classification inputs) over arbitrary
/// geometry, with every option on.
pub fn pdf_geometry(data: &[u8]) {
    let geometry = geometry_of(data);
    let options = PageOptions {
        min_chars_per_page: 30,
        tables: true,
        images: true,
        whitespace_tables: true,
    };
    let _ = analyze_page(1, &geometry, &options);
}

/// PDFium through the service's reader and rasterizer, when the library is bound.
#[derive(Debug)]
pub struct PdfTarget {
    extract: ExtractEngine,
    raster: PdfiumRasterizer,
}

impl PdfTarget {
    /// A target over an already bound library. pdfium-render keeps its bindings in a
    /// process-global cell and allows one bind per process (a second `bind_to_library` fails
    /// with `PdfiumLibraryBindingsAlreadyInitialized`), so a caller that also reads PDFs
    /// itself binds once and hands the same handle here.
    pub fn from_pdfium(pdfium: Arc<Pdfium>) -> Option<PdfTarget> {
        let extract = ExtractEngine::new(Arc::new(PdfiumSource::new(pdfium.clone())), 1).ok()?;
        Some(PdfTarget {
            extract,
            raster: PdfiumRasterizer::from_pdfium(pdfium),
        })
    }

    /// Binds PDFium from `library` (the one bind of this process); `None` when it does not
    /// load.
    pub fn bind(library: &Path) -> Option<PdfTarget> {
        PdfTarget::from_pdfium(bind_pdfium(library).ok()?)
    }

    /// The target for `library`: `None` when no library is configured. A configured library
    /// that does not bind panics, so a misconfigured fuzz run fails loudly instead of
    /// fuzzing only the header check.
    #[allow(clippy::panic)] // A fuzz harness setup error: failing loudly is the point.
    pub fn for_library(library: Option<&Path>) -> Option<PdfTarget> {
        let library = library?;
        match PdfTarget::bind(library) {
            Some(target) => Some(target),
            None => panic!("DOCPROC_PDFIUM_LIBRARY is set but PDFium does not bind"),
        }
    }

    /// The target for `DOCPROC_PDFIUM_LIBRARY`: `None` when unset; panics when it is set but
    /// does not bind (see [`PdfTarget::for_library`]).
    pub fn from_env() -> Option<PdfTarget> {
        let library = std::env::var_os("DOCPROC_PDFIUM_LIBRARY");
        PdfTarget::for_library(library.as_deref().map(Path::new))
    }

    /// Extracts the first pages and renders the first two at a small size.
    pub fn run(&self, data: &[u8]) {
        let job = ExtractJob {
            max_pages: 4,
            requested_max_pages: 4,
            page: PageOptions {
                min_chars_per_page: 30,
                tables: true,
                images: true,
                whitespace_tables: true,
            },
        };
        let _ = self.extract.run(data, &job, &AtomicBool::new(false));
        if !docproc_core::sniff::has_pdf_header(data) {
            return;
        }
        let Ok(document) = self.raster.open(data) else {
            return;
        };
        for page in 1..=document.page_count().min(2) {
            if document.page_size(page).is_ok() {
                let _ = document.render(page, 64, 64);
            }
        }
    }
}

/// The PDF entry point: PDFium when `target` is bound, else only the header check that runs
/// before it.
pub fn pdf(target: Option<&PdfTarget>, data: &[u8]) {
    match target {
        Some(target) => target.run(data),
        None => {
            let _ = docproc_core::sniff::has_pdf_header(data);
        }
    }
}
