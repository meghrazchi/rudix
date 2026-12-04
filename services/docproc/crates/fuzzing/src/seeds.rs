//! Seed inputs of the fuzz targets, built in code so they are reviewable and need no binary
//! fixtures. The hostile PDFs exercise the R15-05 reader caps: form XObjects nested deeper
//! than `MAX_FORM_DEPTH` and a page drawing more than `MAX_PAGE_IMAGES` images.

use docproc_pdf::{MAX_FORM_DEPTH, MAX_PAGE_IMAGES};
use serde_json::json;

/// A PDF from its indirect objects (object `n` is `objects[n - 1]`; object 1 must be the
/// catalog), with a correct cross-reference table.
pub fn pdf_document(objects: &[Vec<u8>]) -> Vec<u8> {
    let mut out = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n".to_vec();
    let mut offsets = Vec::with_capacity(objects.len());
    for (index, body) in objects.iter().enumerate() {
        offsets.push(out.len());
        out.extend_from_slice(format!("{} 0 obj\n", index + 1).as_bytes());
        out.extend_from_slice(body);
        out.extend_from_slice(b"\nendobj\n");
    }
    let xref = out.len();
    out.extend_from_slice(
        format!("xref\n0 {}\n0000000000 65535 f \n", objects.len() + 1).as_bytes(),
    );
    for offset in offsets {
        out.extend_from_slice(format!("{offset:010} 00000 n \n").as_bytes());
    }
    out.extend_from_slice(
        format!(
            "trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n",
            objects.len() + 1
        )
        .as_bytes(),
    );
    out
}

/// A stream object with `dictionary` entries (without `/Length`) and `data`.
pub fn stream(dictionary: &str, data: &[u8]) -> Vec<u8> {
    let mut out = format!("<< {dictionary} /Length {} >>\nstream\n", data.len()).into_bytes();
    out.extend_from_slice(data);
    out.extend_from_slice(b"\nendstream");
    out
}

fn page_tree(resources: &str) -> Vec<Vec<u8>> {
    vec![
        b"<< /Type /Catalog /Pages 2 0 R >>".to_vec(),
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>".to_vec(),
        format!(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources {resources} \
             /Contents 4 0 R >>"
        )
        .into_bytes(),
    ]
}

/// One page with a line of Helvetica text.
pub fn text_pdf() -> Vec<u8> {
    let mut objects = page_tree("<< /Font << /F1 5 0 R >> >>");
    objects.push(stream(
        "",
        b"BT /F1 12 Tf 72 720 Td (Quarterly report for the fuzz corpus) Tj ET\n\
          0 0 m 100 100 l S 72 600 200 100 re S",
    ));
    objects.push(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>".to_vec());
    pdf_document(&objects)
}

/// One page whose content draws a form XObject that draws the next, `depth` forms deep
/// (the innermost is empty). Deeper than `MAX_FORM_DEPTH` routes the document to Python
/// (`page_too_complex`).
pub fn deep_forms_pdf(depth: usize) -> Vec<u8> {
    let first_form = 5;
    let mut objects = page_tree(&format!("<< /XObject << /X0 {first_form} 0 R >> >>"));
    objects.push(stream("", b"q /X0 Do Q"));
    for level in 0..depth {
        let object = first_form + level;
        let body = if level + 1 < depth {
            stream(
                &format!(
                    "/Type /XObject /Subtype /Form /BBox [0 0 612 792] \
                     /Resources << /XObject << /X{} {} 0 R >> >>",
                    level + 1,
                    object + 1
                ),
                format!("/X{} Do", level + 1).as_bytes(),
            )
        } else {
            stream("/Type /XObject /Subtype /Form /BBox [0 0 612 792]", b"")
        };
        objects.push(body);
    }
    pdf_document(&objects)
}

/// One page drawing a 1x1 image `images` times. More than `MAX_PAGE_IMAGES` routes the
/// document to Python (`page_too_complex`).
pub fn image_heavy_pdf(images: usize) -> Vec<u8> {
    let mut objects = page_tree("<< /XObject << /Im0 5 0 R >> >>");
    let mut content = Vec::with_capacity(images * 40);
    for index in 0..images {
        let x = index % 600;
        let y = (index / 600) % 780;
        content.extend_from_slice(format!("q 1 0 0 1 {x} {y} cm /Im0 Do Q\n").as_bytes());
    }
    objects.push(stream("", &content));
    objects.push(stream(
        "/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray \
         /BitsPerComponent 8",
        b"\x80",
    ));
    pdf_document(&objects)
}

/// The hostile PDF seeds: nesting one past the cap and images one past the cap.
pub fn hostile_pdfs() -> Vec<(&'static str, Vec<u8>)> {
    vec![
        ("deep_forms", deep_forms_pdf(MAX_FORM_DEPTH + 4)),
        ("image_heavy", image_heavy_pdf(MAX_PAGE_IMAGES + 1)),
    ]
}

/// Seeds of the PDF target: a plain page, the hostile PDFs, and non-PDF bytes.
pub fn pdf() -> Vec<Vec<u8>> {
    let mut seeds = vec![text_pdf(), deep_forms_pdf(3), image_heavy_pdf(8)];
    seeds.extend(hostile_pdfs().into_iter().map(|(_, pdf)| pdf));
    seeds.push(b"PK\x03\x04\x14\x00\x00\x00\x08\x00".to_vec());
    seeds
}

/// Seeds of the token target (see `targets::token` for the mode byte).
pub fn token() -> Vec<Vec<u8>> {
    let claims = json!({
        "op": "chunk",
        "org": "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f",
        "doc": "5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c",
        "prefix": "uploads/0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f/u/5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c",
        "iat": 1_700_000_000u64,
        "exp": 1_700_000_100u64,
        "nonce": "fuzz-nonce-0000000000",
    });
    let mut signed = vec![1u8];
    signed.extend_from_slice(claims.to_string().as_bytes());
    vec![signed, b"\x00v1.eyJvcCI6Im9jciJ9.c2ln".to_vec(), vec![0]]
}

/// Seeds of the request target (see `targets::request` for the mode byte).
pub fn request() -> Vec<Vec<u8>> {
    let org = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f";
    let doc = "5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c";
    let prefix = format!("uploads/{org}/u/{doc}");
    let job = json!({
        "request_id": "fuzz-1",
        "organization_id": org,
        "document_id": doc,
        "object_key": format!("{prefix}/docproc/base/chunk-rust-input.json"),
        "options": {
            "strategy": "heading_aware",
            "chunk_size_tokens": 64,
            "chunk_overlap_tokens": 8,
            "min_tokens": 1,
            "encoding": "cl100k_base",
            "result_key": format!("{prefix}/docproc/base/chunk-rust.json"),
        },
    });
    let options = json!({
        "pages": [1, 2],
        "languages": "eng",
        "dpi": 200,
        "max_pages": 10,
        "tables": true,
        "result_key": format!("{}/docproc/base/x.json", crate::targets::PREFIX),
    });
    let stored = json!({"version": 1, "pages": [], "source_sha256": "", "options_digest": ""});
    [(0u8, job), (1, options), (2, stored)]
        .into_iter()
        .map(|(mode, value)| {
            let mut seed = vec![mode];
            seed.extend_from_slice(value.to_string().as_bytes());
            seed
        })
        .collect()
}

/// Seeds of the text target: a staged input and raw text with the patterns the stages
/// care about.
pub fn text() -> Vec<Vec<u8>> {
    let staged = json!({"version": 1, "pages": [
        {"page_number": 2, "text": "# Payroll\n\nSSN 123-45-6789. IBAN DE89370400440532013000."},
        {"page_number": 1, "text": "Intro\u{0} page\t\twith  text. Zweiter Satz auf Deutsch."},
    ]});
    vec![
        staged.to_string().into_bytes(),
        "Résumé — naïve café\u{2028}1. Item\n2. Item\n\n## Heading\nمرحبا بالعالم"
            .as_bytes()
            .to_vec(),
        Vec::new(),
    ]
}

/// Seeds of the geometry target: a few glyphs, rulings, and images.
pub fn geometry() -> Vec<Vec<u8>> {
    let mut grid = vec![120, 160, 0];
    for row in 0u8..4 {
        grid.extend_from_slice(&[1, 0, 10, 0, 10 + row * 20, 0, 200, 0, 10 + row * 20]);
        grid.extend_from_slice(&[0, b'A' + row, 0, 20, 0, 20 + row * 20, 6, 10]);
    }
    grid.extend_from_slice(&[3, 0, 50, 0, 50, 0, 90, 0, 90]);
    vec![grid, vec![0; 3], (0u8..=255).collect()]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn documents_have_a_valid_cross_reference_table() {
        let pdf = text_pdf();
        let find = |needle: &[u8]| {
            pdf.windows(needle.len())
                .rposition(|w| w == needle)
                .unwrap_or(0)
        };
        assert!(pdf.starts_with(b"%PDF-1.7"));
        let tail = String::from_utf8_lossy(&pdf[find(b"startxref\n") + 10..]).into_owned();
        let startxref: usize = tail
            .lines()
            .next()
            .and_then(|n| n.parse().ok())
            .unwrap_or(0);
        assert!(pdf[startxref..].starts_with(b"xref\n0 6\n"));
        let second = find(b"2 0 obj");
        let entry = format!("{second:010} 00000 n ");
        assert!(pdf.windows(entry.len()).any(|w| w == entry.as_bytes()));
    }

    #[test]
    fn hostile_seeds_pass_the_caps() {
        let deep = deep_forms_pdf(MAX_FORM_DEPTH + 4);
        let deep_text = String::from_utf8_lossy(&deep);
        assert!(deep_text.contains(&format!("/X{} ", MAX_FORM_DEPTH + 3)));
        let images = image_heavy_pdf(MAX_PAGE_IMAGES + 1);
        let draws = String::from_utf8_lossy(&images).matches("/Im0 Do").count();
        assert_eq!(draws, MAX_PAGE_IMAGES + 1);
        assert_eq!(hostile_pdfs().len(), 2);
        assert_eq!(pdf().len(), 6);
        assert_eq!(token().len(), 3);
        assert_eq!(request().len(), 3);
        assert_eq!(text().len(), 3);
        assert_eq!(geometry().len(), 3);
    }
}
