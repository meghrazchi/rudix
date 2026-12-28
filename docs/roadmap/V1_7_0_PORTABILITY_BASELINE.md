# v1.7.0 - Organization Export and Import Scale Baseline

## Metadata

- `Owner`: Rudix maintainers
- `Status`: Measured on the test harness (R17-11)
- `Related Docs`: [V1_7_0_IMPLEMENTATION_PLAN.md](./V1_7_0_IMPLEMENTATION_PLAN.md)

## What is measured

One organization with 2,000 documents and 20,000 chunks (one generated row in every other
exported table) is exported, then validated and applied into an empty second database.
Peak Python memory is measured with `tracemalloc` for the export step and for validate plus
apply, and must stay under 400 MiB.

The numbers are in [V1_7_0_PORTABILITY_BASELINE.json](./V1_7_0_PORTABILITY_BASELINE.json),
written by the test on every run. The database is SQLite and object storage is a fake, so the
durations are a regression signal only, not a production capacity figure. Production sizing
needs the same run against PostgreSQL and MinIO (operator work, deferred).

## Run on demand

The test is skipped by default (marker `slow`):

```bash
cd backend
RUDIX_RUN_SLOW_TESTS=1 .venv/bin/python -m pytest tests/test_portability_scale_r1711.py --no-cov
```

Note: the test harness reads tables in batches of 1,000 rows for this test. The default test
batch of 2 rows is only meant for paging tests and makes a large export very slow.
