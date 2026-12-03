# v1.5.0 text stage parity (R15-06)

This file compares the docproc text operations (`POST /v1/normalize-scan` and
`POST /v1/chunk`, crate `services/docproc/crates/text`) with the Python text stages. Every
number below was measured on one machine; none is an estimate. Anything that could not be
measured there is listed as a procedure under "Still to measure".

## What is compared, and how

`backend/scripts/docproc_text_parity.py fixtures` runs the Python implementation on a fixed
set of inputs and writes its outputs to
`services/docproc/crates/text/tests/fixtures/python_parity.json`. The Rust test
`crates/text/tests/python_parity.rs` checks the crate against that file. The backend test
`tests/test_docproc_text_patterns_r15_06.py` recomputes the file, so a change to the Python
implementation without a matching Rust change fails CI.

```bash
cd backend && .venv/bin/python scripts/docproc_text_parity.py check   # files are current
cd services/docproc && CARGO_BUILD_JOBS=4 cargo test -p docproc-text   # Rust equals Python
```

`check` (and `bench`) import the backend settings, so they need the required settings
variables in the environment, as the other backend scripts do.

- Date (UTC): 2026-12-03
- Machine: Apple M4, 10 logical cores, macOS; Python 3.13 with the backend's
  `tiktoken`; Rust `tiktoken-rs` 0.12 and `regex` 1.
- Inputs: 30 cases.
  - 6 hand-written edge cases:
    - every Python line and space boundary, including U+001C to U+001F and U+2028;
    - control characters;
    - Markdown headings, setext headings, lists, tables and code fences;
    - sentence ends with quotes and digits;
    - PII next to each lookahead of the DLP patterns;
    - text in en, de, es and fr;
    - multi-byte characters cut by a token window, and unordered or duplicate page numbers.
  - The 24 small files of the R15-01 corpus: their extracted pages, with the OCR text merged
    the way the pipeline merges it.
- Chunk configurations:
  - Edge cases run every ported strategy at three settings: 700 / 120 tokens, 40 / 8 tokens,
    and 12 / 3 tokens with the o200k encoding (`gpt-4o`). They are chunked on the raw pages,
    so the strategies see every boundary character.
  - Corpus cases run every strategy at 700 / 120 and 40 / 8 on the cleaned pages, as the
    pipeline does.
  - That is 396 strategy runs, producing 2,942 chunks.

## Parity

| Check | Result |
|---|---|
| Cleaned pages (page number, character count, SHA-256 of the text) | 63 of 63 pages equal |
| Cleaning statistics (8 counters) | 30 of 30 cases equal |
| Language (code and confidence) | 30 of 30 equal (en 17, es 5, de 4, fr 3, none 1) |
| DLP finding counts per category | 30 of 30 equal (28 findings: phone 7, card 6, email 6, SSN 5, IBAN 4) |
| Chunks (index, page number, token count, SHA-256 of the text, section path, block type) | 2,942 of 2,942 equal over 396 strategy runs |

The worker computes `chunk_hash` from the chunk text with its own function (as on the Python
path), so equal text gives an equal `chunk_hash`. Embedding reuse is therefore unaffected.
A deliberate change to one chunk boundary makes `python_parity` fail; this was checked
once by changing the fixture.

The whole worker path is covered too: `tests/test_docproc_text_stages_r15_06.py` runs a document
through the real task with docproc emulated from the staged input. The result matches the
Python path: the same chunk rows (text, token count, citation page and `chunk_hash`), the
same language and confidence, and the same DLP result. Shadow mode records `match` for both
stages.

## Local CPU timing

```bash
cd backend && .venv/bin/python scripts/docproc_text_parity.py bench --repeat 10
cd services/docproc && cargo run --release -p docproc-text --example text_bench -- 10
```

Both commands time the same work on the 24 corpus cases of the fixture (37,983 characters):

- the clean stage's pass: cleaning, then language detection and DLP over the joined text;
- the six ported strategies at 700 / 120 tokens over the cleaned pages.

Both produce 193 chunks. Each figure is the median of 10 runs after one warm-up run. The
table shows three invocations of each, made one after the other on an otherwise busy
machine (load average about 5).

| Work | Python (ms) | Rust (ms) |
|---|---|---|
| Normalize, language, DLP (24 cases) | 7.45 / 7.62 / 7.86 | 0.95 / 1.02 / 1.07 |
| Six strategies (24 cases, 193 chunks) | 13.28 / 13.74 / 14.05 | 5.91 / 6.09 / 6.42 |

- An earlier Python invocation under heavier load measured 16.16 / 29.53 ms. It is left out
  of the table.
- Rust time covers in-process work only. A docproc job also stages its input, makes an HTTP
  call and does an object storage round trip, which take longer than these CPU times on
  small documents.
- The text stages were already under 0.5% of the CPU-bound ingestion time in the R15-01
  baseline (OCR and PDF extraction are about 98%). The benefit of this package is that
  CPU work leaves the worker, not a shorter document latency.

## Choices this work fixed

- **DLP patterns are generated, not copied.**
  - The Rust `regex` crate has no look-around. `backend/scripts/docproc_corpus/dlp_patterns.py`
    turns each pattern of `dlp_service._DLP_PATTERNS` into a Rust pattern plus guards: a
    negative lookahead becomes a capture group checked after the match.
  - A rejected match restarts the search one character after its start, which is what
    Python's backtracking does when the lookahead sits at a fixed offset.
  - The converter refuses any pattern it cannot translate exactly: a lookahead after a
    variable-width part, a lookbehind, a backreference, or another flag.
  - Its output, `crates/text/src/dlp_patterns.json`, is embedded in the binary. The backend
    test fails if the file differs from what the Python definitions generate now.
  - `re.ASCII` patterns run as `(?-u)`. In Unicode patterns, `\s` gains U+001C to U+001F,
    which Python treats as space.
- **Python string rules are ported, not approximated.** This covers `str.isspace`,
  `str.strip`, the `str.splitlines` boundaries and code-point lengths.
- **Tokenization.**
  - `tiktoken-rs` with the same BPE ranks.
  - `encode_ordinary` matches Python's `disallowed_special=()`.
  - Decoding is lossy UTF-8 (U+FFFD), as in Python.
  - The worker resolves the encoding name from the embedding model with the Python
    `resolve_encoding` and sends it in the request, so both sides use the same table.
- **One pass for the clean stage.**
  - `/v1/normalize-scan` cleans the pages and returns the language and DLP counts of the same
    cleaned text.
  - The worker uses that language instead of detecting again.
  - It stores the counts (no text) in the clean stage metrics (`docproc_dlp`). The dlp stage
    applies the configured policy to those counts (`dlp_result_from_findings`) and does not
    read or scan the text again.
- **Staged input.**
  - Cleaning and chunking read their pages from stage artifacts in PostgreSQL, which the
    service cannot read.
  - The job's `prepare` step writes the pages as
    `<prefix>/docproc/<version>/<stage>-<engine>-input.json` in the document's own folder.
  - The service accepts an input only below `<prefix>/docproc/`, only as `.json`, and never
    equal to the result key. It reuses a stored result only when the SHA-256 of the input
    and the options digest match. The options digest starts with an output-version tag
    (`chunk-v1`, `normalize-scan-v1`) that a release changing the output bumps, so a retry
    after an upgrade never reuses an older result.
  - Since R15-07 the text operations apply the job memory budget: an input whose size times
    8 exceeds `DOCPROC_MAX_JOB_MEMORY_BYTES` is refused with `payload_too_large` before it
    is parsed (the backend runs the stage in Python); the defaults admit every input the
    store accepts. The staged-input parser and every chunker have a fuzz target (`text`).

## Behaviour differences from the Python path

- `hierarchical` and `adaptive_hybrid` stay in Python. The chunk stage falls back with reason
  `unsupported` and makes no call.
- The IBAN pattern's `\b` follows the `regex` crate's Unicode word definition. It can differ
  from Python's next to combining marks, connector punctuation other than `_`, and numeric
  characters that are not decimal digits (category No). No corpus or edge case contains
  these, and the counts are equal on every case. The difference is documented, not
  hidden.
- Page text that is not valid Unicode (a lone surrogate) cannot be staged as UTF-8. The stage
  stays on Python with reason `unsupported`.
- A failed write of the staged input falls back with reason `stage_input_failed`.

## Not moved

- Upload hashing stays in Python: streamed `hashlib` SHA-256 is already native code.
- DOCX and TXT extraction stay in Python. The R15-01 baseline shows no real cost for them,
  which is the plan's condition for moving them.

## Still to measure (procedures)

- **Staging soak.** Run the text stages with `INGEST_CLEAN_ENGINE=shadow` and
  `INGEST_CHUNK_ENGINE=shadow` for at least one week of staging traffic. Every `docproc`
  pipeline event for `clean` and `chunk` must record `match`. Investigate each `mismatch`
  with its `differing` field names: they are counts and hashes only, never text.
- **Linux timings.** Repeat the two `bench` commands on the production worker image and
  hardware, and record the results next to the table above.
