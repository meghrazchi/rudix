# Ingestion Throughput: Measurements, Decisions, Rejected Options

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Implemented on `perf/ingestion-throughput` (not merged)
- `Related Docs`: [Runbook](../27_INGESTION_AND_WORKERS_RUNBOOK.md) ("Ingestion throughput"),
  [Monitoring](../12_EVALUATION_AND_MONITORING.md) ("Ingestion throughput"),
  [V1_5_0_INGEST_BASELINE.md](./V1_5_0_INGEST_BASELINE.md)

## Goal

Shorten the time from an upload to an indexed document, for one document and for many at once,
without changing extracted text, chunks, or vectors, and without weakening retries, leases,
scanning before indexing, or organization scoping.

## How it was measured

`backend/scripts/ingest_e2e_benchmark.py` starts a real Celery prefork worker with the
production task code against a real PostgreSQL 17 in a local container. Everything else is
local: the broker is kombu's filesystem transport, object storage is a directory, and the
embedding provider and Qdrant are stubs with an explicit latency. It records the wall time and
SQL statements of each stage, the gaps between stages, the longest event-loop gap, and the
summed resident memory of the worker's process tree (sampled with `ps`; shared pages count
once per process, so it overstates the real use).

    python scripts/ingest_e2e_benchmark.py --label <label> --repeats 3 \
      --database-url postgresql+asyncpg://...@127.0.0.1:55432/rudix_bench

Parameters of every run: 300 ms per embedding request, 5 ms per Qdrant call, 10 ms broker poll,
worker concurrency 2 unless stated. Machine: Apple M4 (arm64, 10 cores), macOS, Python 3.13.5.
Each figure is the median run (by mean latency) of three. "Before" is `develop` at `902c27cc`
with only the harness added.

The figures were taken at `c50271f5`, before the last review fixes (slot handover between tasks,
retry of a lost page). Old and new code were then compared on Linux (2 CPUs, 2 GB, two scans of
24 pages with 38 small documents, nine alternating pairs): the mean went from 13.86 s to 14.98 s,
a paired difference of +1.12 s with a 95 percent interval of plus or minus 2.09 s. No slowdown was
detected, but one of up to about 3 s on the mean is not ruled out.

What these figures do not show: a real provider, a real Qdrant, RabbitMQ, MinIO, Linux, or a
container CPU limit. The large PDFs repeat pages of the parity corpus. Other work ran on the
machine between runs; single repeats of the bursts differ by up to 70 percent
(7.3 s to 12.4 s mean latency for `burst_small_40` after).

## Results

Seconds from submission to indexed. "Budget 2" is the new code with `INGEST_CPU_BUDGET=2`,
which is what the default container limits (2 CPUs, 4 GiB) resolve to; "after" had the ten
cores of the machine, of which one document uses at most four processes.

| Workload | Before | After, budget 2 | After |
|---|---|---|---|
| Small TXT | 0.83 | not run | 0.74 |
| Small DOCX | 0.81 | not run | 0.68 |
| Text PDF, 200 pages | 2.51 | 1.66 | 1.45 |
| Table PDF, 300 pages | 6.13 | 2.64 | 2.13 |
| Scanned PDF, 48 pages | 13.91 | 7.84 | 4.48 |

Forty documents submitted at once: small ones only, or 38 small ones behind two scans of 24
pages. "First" is the first indexed document, "all" the last one.

| Workload | Run | Mean | First | All |
|---|---|---|---|---|
| 40 small | before | 17.70 | 17.08 | 18.26 |
| 40 small | after | 9.30 | 1.44 | 17.35 |
| 40 small | after, budget 2 | 8.03 | 1.43 | 14.46 |
| 38 small, 2 scans | before | 24.21 | 23.55 | 24.83 |
| 38 small, 2 scans | after | 10.70 | 4.25 | 17.09 |
| 38 small, 2 scans | after, budget 2 | 11.81 | 4.63 | 18.65 |
| 40 small, concurrency 4 | before | 8.88 | 8.46 | 9.27 |
| 40 small, concurrency 4 | after | 4.47 | 1.01 | 7.84 |
| 38 small, 2 scans, concurrency 4 | before | 12.46 | 11.93 | 13.42 |
| 38 small, 2 scans, concurrency 4 | after | 8.00 | 1.33 | 13.39 |

Reading them:

- One large document gains most: extraction of the scan fell from 13.0 s to 3.7 s, and the
  table PDF from 2.9 s to 1.0 s; its chunk stage from 1.2 s to 0.3 s and its embed stage
  from 1.4 s to 0.4 s (four requests at once).
- In a burst the mean latency halves because documents finish one after another instead of all
  at the end. The time until the last small document is indexed hardly changes (18.26 s to 17.35 s,
  within the spread of the runs): the worker processes mostly wait for the embedding request.
- That total is bought with worker concurrency: with four processes instead of two it is
  about half, before and after.
- SQL statements fell from 727 to 263 (text PDF) and from 1,724 to 382 (table PDF).
- Peak memory of the process tree rose with the parallel processes: 708 to 1,296 MB for one
  scan, 846 to 2,177 MB for the mixed burst (1,169 MB with budget 2). The largest single
  process stayed below the 512 MB of `INGEST_MEMORY_CEILING_MB` (at most 335 MB after, 478 MB
  before).
- The longest event-loop gap during OCR fell from 0.23 s to under 0.03 s.

## What was built

| Change | Setting (default) | Why the output is the same |
|---|---|---|
| OCR and large PDFs on page worker processes | `INGEST_PAGE_WORKERS` (4), `INGEST_CPU_BUDGET` (derived), `INGEST_PDF_PARALLEL_MIN_PAGES` (64), `INGEST_PDF_BATCH_PAGES` (8), `INGEST_OCR_PAGE_TIMEOUT_SECONDS` and `INGEST_PDF_PAGE_TIMEOUT_SECONDS` (0, off) | Same page functions; `test_page_worker_parity.py` compares results with the in-process path on corpus files |
| Pages with nothing painted skip rendering and OCR | none | A blank page was recognized as empty text before; compared in the same test |
| Fast lane: one message runs several stages | `INGEST_FAST_LANE` (true), `INGEST_FAST_LANE_MAX_CHUNKS` (96) | Same stage code, rows, leases, and order; `test_ingestion_fast_lane.py` kills the worker in every stage and redelivers |
| Page and chunk rows in batches of 500 | none | `test_chunk_writes.py` compares stored rows with the previous writes on SQLite and PostgreSQL |
| Concurrent embedding requests with a limit that backs off | `EMBEDDING_MAX_CONCURRENT_BATCHES` (1 before, 4 now) | Batches and vectors keep their order; existing tests compare with sequential runs |
| Equal chunk texts of one batch are embedded once | none | Same text and model |

## Decisions

- **Processes, not threads.** PyMuPDF holds the GIL for a page and is not thread-safe. Children
  are started with `subprocess`: Celery's prefork children are daemonic and may not use
  `multiprocessing`, and forking a process with threads is unsafe on macOS.
- **No orphans.** A child reads from a pipe and ends when it closes, which the kernel does when
  the worker is killed. On Linux it also asks the kernel to kill it with its parent
  (`PR_SET_PDEATHSIG`), which works inside native code. Elsewhere a timer with the default
  signal action, armed for every page, is the last resort (the longest task limit). A test
  kills the parent with SIGKILL and waits for the children to end.
- **A budget per container.** Lock files, so a killed worker leaks nothing and no new service is
  needed. The first process of a task needs no slot, so a large document never blocks another
  one; at worst there is one process per task above the budget. The budget derived from the
  memory limit reserves `INGEST_MEMORY_CEILING_MB` for the worker's real number of processes.
- **The PDF threshold is 64 pages.** Starting children costs an import (0.14 s measured) and
  opening the file. The threshold was chosen, not tuned.
- **The rate limit defence is per process.** Halving on a refusal and recovering slowly needs no
  shared state. Several workers can still exceed a quota together; each then backs off.
- **No page time limit by default.** `OCR_PAGE_TIMEOUT_SECONDS` never had an effect on the
  Python path. A first version of this change enforced it, which would have turned slow large
  pages into empty pages of an indexed document (found in review). It has no effect again; the
  limits for page workers are separate settings and off. The only case where the output can
  differ is a page over a limit that an operator set.
- **A lost page fails the stage.** A page that ends two processes raises a transient error, so
  the task's normal retries apply. It is never stored as an empty page, and never tried in the
  task's own process, which it could end as well. Any lost page raises an alert.
- **Slots are handed over.** A task gives up an extra slot after one second when another task
  waits. Handing over after every batch would restart a child (0.14 s) for each one.
- **`WORKER_POOL_INGEST_CONCURRENCY` stays 2.** Four processes halve the time of a burst here,
  but double the database connections and the reserved memory, and were not measured inside a
  2 CPU container. Operators with many small uploads should try 4 first: with the default 4 GiB
  the derived budget still fits.

## Rejected or not done

| Candidate | Decision and reason |
|---|---|
| Grayscale rendering for OCR | Rejected: PyMuPDF returned empty text for grayscale pixmaps. |
| Lower OCR resolution | Not a default: at 200 dpi a page took 0.17 to 0.21 s instead of 0.22 to 0.29 s, but the Spanish scan's text changed (similarity 0.98). `OCR_IMAGE_DPI` already allows it. |
| Uncompressed intermediate OCR PDF | Rejected: same text, a few percent faster. |
| Skipping OCR on pages with text | Exists: only candidate pages without enough text are recognized. |
| Embedding while later pages are still extracted | Rejected: the DLP scan must finish before anything becomes searchable, and chunking is a small part of the time. |
| Qdrant writes without waiting | Rejected: an error would stay unseen, and it was not possible to measure a real Qdrant here. |
| Reuse of vectors across documents, graph work after `indexed`, prefetch of 1 | Exist already. |
| Extraction inside `documents.process` | Not done: saves one message, adds failure cases to the claim. |
| Fair share per organization in the queue | Not done: one organization's burst can still occupy the pool. Needs a scheduler or a queue per tenant class; requeueing with a countdown holds messages in the worker. |
| One embedding limit across all workers | Not done: needs shared state in Redis; decide with a measured provider quota. |
| Reuse of the OCR result on reindex | Not done: needs a stored artifact with its own deletion and retention rules. |

## Second round: full text pages and correct text

The first round kept the output the same. This one changes extracted text where it was wrong,
and removes the largest cost of text PDFs.

### Accuracy

`backend/scripts/ingest_accuracy_benchmark.py` runs the pipeline's own extraction, cleaning,
and chunking over generated files and counts facts in the finished chunks: a sentence is
complete, a table value stands under its header in the row of its label, sentences are in
order, a passage has its section and page, running lines do not repeat. "Before" is the code
at `52d131dd` with the same checks. The unseen set was written before the changes and scored
once, after the last change; nothing was repaired after it.

| Facts right | Tuned, before | Tuned, after | Unseen, before | Unseen, after |
|---|---|---|---|---|
| Table cells | 23/39 | 39/39 | 43/54 | 53/54 |
| Complete text | 18/44 | 44/44 | 22/40 | 37/40 |
| Reading order | 5/11 | 11/11 | 5/8 | 8/8 |
| Section | 26/29 | 29/29 | 17/22 | 21/22 |
| Page | 4/4 | 4/4 | 1/2 | 1/2 |
| No repeated lines | 2/9 | 8/9 | 3/7 | 6/7 |
| All | 78/136 | 135/136 | 91/133 | 126/133 |

No unseen document got worse. Of the seven failures left, four are one Arabic file whose
generated text layer names a wrong character for the letter lam (only OCR could read it),
and the others are a running header, a dash list, and one cell of a scan.

The parity corpus and the 71 OCR benchmark documents were compared before and after: 13
differ, each was read and is an improvement (tables in their place, encodings, headers of
continued tables). The scans are the same except for one repeated table header.

The same author wrote the rules and both sets, and all files are generated. The figures show
that a layout works, not how often customer files have it.

### Speed

Milliseconds, median of five alternating runs of old and new code, in one process.
Machine: Apple M4 (10 cores, 16 GB), macOS, Python 3.13.5. It was not quiet (load 23 to 38), so
processor time is the figure to compare; wall time only shows the direction.

| Work | Processor, before | after | Wall, before | after |
|---|---|---|---|---|
| Extraction, full text page | 62.2 | 15.5 | 78.5 | 17.4 |
| Extraction, full page with a header line | 68.8 | 16.6 | 95.2 | 20.4 |
| Extraction, page with a table of 25 rows | 46.1 | 41.5 | 83.7 | 48.0 |
| Full text page to chunks, page workers | not measured | not measured | 38.0 | 13.7 |
| DOCX with a table of 600 rows, to chunks | 175 | 92 | 246 | 100 |
| TXT of 1.5 MB, to chunks | 691 | 459 | 1053 | 532 |

The table page is within the noise. Scans were not made faster. The time from upload to
indexed was not measured again: `ingest_e2e_benchmark.py` needs a PostgreSQL container.

### What changed

- The table finder of PyMuPDF took about 85 percent of a full text page. It runs only on pages
  that draw lines in both directions, which every ruled table needs.
- PDF: reading order, form rows, list marks, raised note numbers, merged cells, tables in
  their place, and right-to-left lines and tables by the place of each letter. Browsers store
  Arabic with the words in reverse, and the cells of ruled tables had their letters in reverse.
- DOCX: list numbers, heading styles, merged and empty cells, notes, text boxes, content
  controls, insertions. TXT: UTF-16, Windows-1252, Windows-1256.
- Chunking: running lines that differ on left and right pages, printed page numbers with an
  offset.

### Existing documents

They keep their text and vectors until they are reindexed. A reindex can change chunks, and
the section numbers of a DOCX, because paragraphs that were lost count now.
There is no migration and no new setting.

### Rejected or not done in this round

| Candidate | Decision and reason |
|---|---|
| Faster OCR | Not done: about 80 percent of a clean page is one call of Tesseract; a lower resolution was rejected before. |
| A faster reader for ruled tables | Not done: most of the time of a table page is inside PyMuPDF. |
| Always sorting blocks by place | Rejected: columns and text around figures are usually right in the file. A block only waits for those above it. |
| Running lines in files of two pages | Not done: a repeated line cannot be told from a heading there. |
| OCR for text layers with wrong letters | Not done: the letters are valid ones, so finding them needs a language check. |
| Bullets of nested lists that are drawings | Not done: they are not in the text. |

### Rollback of this round

`PDF_EXTRACTION_ALIGNED_TABLES=false` gives the earlier PDF layout rules, without tables that
have no ruling lines. The DOCX, TXT, and running line changes have no switch: revert the
commits. Reindex the documents that were processed in between.

## Rollback

Set `INGEST_PAGE_WORKERS=1`, `INGEST_FAST_LANE=false`, and `EMBEDDING_MAX_CONCURRENT_BATCHES=1`
and restart the ingest workers. There is no migration. Messages in flight finish either way:
a redelivered message resumes the stage it holds also when the fast lane is off. When rolling
back to a release without the fast lane, a stage held by a killed message waits for its lease
(`INGEST_STAGE_LEASE_SECONDS`) and the reaper.
