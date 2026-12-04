//! Content sniffing before a native parser sees the bytes (R15-07).
//!
//! PDFium accepts a document whose `%PDF` header starts at any offset from 0 to 1024
//! inclusive (`CPDF_Parser::GetHeaderOffset` loops `offset <= 1024`) and refuses anything
//! else; checking the same rule first means a ZIP (a DOCX or a zip bomb),
//! an image, or any other non-PDF object never reaches the C library at all. The outcome is
//! the one PDFium would give (`pdf_malformed` for extraction, `pdf_open_failed` pages for
//! OCR), so parity with the Python path is unchanged.

/// The last offset at which the `%PDF` header may start (PDFium's own search window,
/// inclusive).
pub const PDF_HEADER_WINDOW: usize = 1024;

const PDF_MAGIC: &[u8] = b"%PDF";

/// Whether `bytes` carries a PDF header starting at an offset up to [`PDF_HEADER_WINDOW`].
pub fn has_pdf_header(bytes: &[u8]) -> bool {
    let window = &bytes[..bytes.len().min(PDF_HEADER_WINDOW + PDF_MAGIC.len())];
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
        let mut at_the_last_offset = vec![b' '; PDF_HEADER_WINDOW];
        at_the_last_offset.extend_from_slice(b"%PDF-1.4");
        assert!(has_pdf_header(&at_the_last_offset));
        let mut too_late = vec![b' '; PDF_HEADER_WINDOW + 1];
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
