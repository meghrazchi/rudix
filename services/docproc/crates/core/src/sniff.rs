//! Content sniffing before a native parser sees the bytes (R15-07).
//!
//! PDFium accepts a document whose `%PDF` header starts within its first 1024 bytes and
//! refuses anything else; checking the same rule first means a ZIP (a DOCX or a zip bomb),
//! an image, or any other non-PDF object never reaches the C library at all. The outcome is
//! the one PDFium would give (`pdf_malformed` for extraction, `pdf_open_failed` pages for
//! OCR), so parity with the Python path is unchanged.

/// How far into the object the `%PDF` header may start (PDFium's own search window).
pub const PDF_HEADER_WINDOW: usize = 1024;

const PDF_MAGIC: &[u8] = b"%PDF";

/// Whether `bytes` carries a PDF header within [`PDF_HEADER_WINDOW`] bytes.
pub fn has_pdf_header(bytes: &[u8]) -> bool {
    let window = &bytes[..bytes.len().min(PDF_HEADER_WINDOW + PDF_MAGIC.len() - 1)];
    window
        .windows(PDF_MAGIC.len())
        .any(|candidate| candidate == PDF_MAGIC)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_a_header_inside_the_window_only() {
        assert!(has_pdf_header(b"%PDF-1.7\n"));
        assert!(has_pdf_header(b"%PDF"));
        let mut junk_first = vec![b' '; PDF_HEADER_WINDOW - 1];
        junk_first.extend_from_slice(b"%PDF-1.4");
        assert!(has_pdf_header(&junk_first));
        let mut too_late = vec![b' '; PDF_HEADER_WINDOW];
        too_late.extend_from_slice(b"%PDF-1.4");
        assert!(!has_pdf_header(&too_late));
    }

    #[test]
    fn refuses_archives_images_and_short_objects() {
        for bytes in [
            &b""[..],
            b"%PD",
            b"PK\x03\x04\x14\x00\x06\x00",
            b"\x89PNG\r\n\x1a\n",
            b"\xff\xd8\xff\xe0",
            b"%!PS-Adobe-3.0",
        ] {
            assert!(!has_pdf_header(bytes), "{bytes:?}");
        }
    }
}
