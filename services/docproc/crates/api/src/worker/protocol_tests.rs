use super::*;
use docproc_core::ocr::PageWarning;

fn extract_request() -> WorkerRequest {
    WorkerRequest::Extract(ExtractRequest {
        max_pages: 10,
        requested_max_pages: 20,
        page: PageOptions {
            min_chars_per_page: 30,
            tables: true,
            images: false,
            whitespace_tables: true,
        },
    })
}

fn ocr_request() -> WorkerRequest {
    WorkerRequest::Ocr(OcrRequest {
        pages: vec![1, 3, 2],
        languages: "eng+deu".into(),
        dpi: 300,
        page_timeout_ms: 30_000,
        max_page_pixels: 40_000_000,
        max_in_flight: 2,
    })
}

fn round_trip<T>(message: &T) -> T
where
    T: Serialize + for<'de> Deserialize<'de>,
{
    let mut pipe = Vec::new();
    let Ok(payload) = to_payload(message) else {
        unreachable!("serializes");
    };
    assert!(write_frame(&mut pipe, &payload).is_ok());
    assert_eq!(pipe, encode_frame(&payload));
    let Ok(read) = read_frame(&mut pipe.as_slice(), MAX_RESPONSE_BYTES) else {
        unreachable!("reads back");
    };
    let Ok(parsed) = from_payload(&read) else {
        unreachable!("parses back");
    };
    parsed
}

#[test]
fn requests_round_trip() {
    for request in [extract_request(), ocr_request()] {
        assert_eq!(round_trip(&request), request);
    }
}

#[test]
fn responses_round_trip() {
    let responses = [
        WorkerResponse::Extract {
            page_count: 3,
            pages: vec![Page::failed(1, "page_read_failed"), Page::default()],
        },
        WorkerResponse::Ocr {
            pages: vec![
                OcrPage::completed(1, "Hello\n\nworld", 91, 12),
                OcrPage::failed(2, PageWarning::PdfOpenFailed, 0),
            ],
        },
        WorkerResponse::OpenError(OpenFailure::Encrypted),
        WorkerResponse::OpenError(OpenFailure::Malformed),
    ];
    for response in responses {
        assert_eq!(round_trip(&response), response);
    }
}

#[test]
fn a_request_and_the_pdf_follow_each_other_on_one_stream() {
    let mut pipe = Vec::new();
    let header = to_payload(&ocr_request()).unwrap_or_default();
    assert!(write_frame(&mut pipe, &header).is_ok());
    assert!(write_frame(&mut pipe, b"%PDF-1.7 body").is_ok());
    let mut reader = pipe.as_slice();
    let first = read_frame(&mut reader, MAX_HEADER_BYTES).unwrap_or_default();
    assert_eq!(
        from_payload::<WorkerRequest>(&first).ok(),
        Some(ocr_request())
    );
    let second = read_frame(&mut reader, 64).unwrap_or_default();
    assert_eq!(second, b"%PDF-1.7 body");
    assert!(reader.is_empty());
}

#[test]
fn truncated_frames_are_errors() {
    let frame = encode_frame(b"0123456789");
    for cut in [0, 3, 8, 9, frame.len() - 1] {
        let result = read_frame(&mut &frame[..cut], 1024);
        assert!(matches!(result, Err(FrameError::Truncated)), "cut {cut}");
    }
}

#[test]
fn oversize_and_empty_lengths_are_errors() {
    let frame = encode_frame(b"0123456789");
    assert!(matches!(
        read_frame(&mut frame.as_slice(), 9),
        Err(FrameError::TooLarge)
    ));
    assert!(read_frame(&mut frame.as_slice(), 10).is_ok());
    // A huge announced length is refused before anything is allocated or read.
    let mut huge = u64::MAX.to_le_bytes().to_vec();
    huge.extend_from_slice(b"x");
    assert!(matches!(
        read_frame(&mut huge.as_slice(), MAX_RESPONSE_BYTES),
        Err(FrameError::TooLarge)
    ));
    let empty = encode_frame(b"");
    assert!(matches!(
        read_frame(&mut empty.as_slice(), 1024),
        Err(FrameError::Empty)
    ));
    assert!(matches!(frame_length([0; 8], 1), Err(FrameError::Empty)));
}

#[test]
fn garbage_payloads_are_invalid() {
    for payload in [
        b"not json".as_slice(),
        b"{}",
        b"{\"extract\":{\"max_pages\":1}}",
        b"{\"shell\":{}}",
        b"{\"open_error\":\"unknown\"}",
    ] {
        assert!(matches!(
            from_payload::<WorkerRequest>(payload),
            Err(FrameError::Invalid)
        ));
        assert!(matches!(
            from_payload::<WorkerResponse>(payload),
            Err(FrameError::Invalid)
        ));
    }
    let extra = b"{\"open_error\":\"malformed\",\"leak\":1}";
    assert!(from_payload::<WorkerResponse>(extra).is_err());
}

#[test]
fn errors_name_no_payload() {
    for error in [
        FrameError::Empty,
        FrameError::TooLarge,
        FrameError::Truncated,
        FrameError::Invalid,
        FrameError::Io(std::io::Error::other("detail")),
    ] {
        assert!(!error.to_string().contains("detail"));
    }
}

#[tokio::test]
async fn async_reads_match_sync_reads() {
    let frame = encode_frame(b"payload");
    let read = read_frame_async(&mut frame.as_slice(), 64).await;
    assert_eq!(read.ok(), Some(b"payload".to_vec()));
    let cut = &frame[..frame.len() - 2];
    assert!(matches!(
        read_frame_async(&mut &cut[..], 64).await,
        Err(FrameError::Truncated)
    ));
    assert!(matches!(
        read_frame_async(&mut &frame[..4], 64).await,
        Err(FrameError::Truncated)
    ));
    assert!(matches!(
        read_frame_async(&mut frame.as_slice(), 3).await,
        Err(FrameError::TooLarge)
    ));
    let empty = encode_frame(b"");
    assert!(matches!(
        read_frame_async(&mut empty.as_slice(), 3).await,
        Err(FrameError::Empty)
    ));
}
