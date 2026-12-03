# 1.2.0 token baseline

Status: not recorded yet. R12-01 delivers the measurement; the numbers need a run against a
stack with a real model and the accuracy evaluation set (no such run was possible while the
package was built, and no figure is invented here).

Record it with:

```bash
cd backend
RUDIX_API_BASE_URL=<api>/api/v1 RUDIX_API_TOKEN=<token> \
  python scripts/token_baseline_report.py --organization-id <uuid> \
    --questions tests/fixtures/accuracy_smoke/questions.json \
    --accuracy-report ../artifacts/accuracy-eval-report.json \
    --label "<model and settings>" --output ../docs/roadmap/V1_2_0_TOKEN_BASELINE.md
```

The command overwrites this file with: tokens, cost, and provider calls per question and per
stage (p50, p95), the cache hit rate per stage, and the accuracy metrics. Later 1.2.0
packages (R12-02 to R12-10) report their delta against that table. Exit criterion of R12-01:
the table is recorded on the evaluation set before another package changes a default.

The not-found threshold calibration record lives in
`V1_2_0_NOT_FOUND_CALIBRATION.md` (this file is overwritten by the report script).

The record of each default change (before and after) and the rollout procedure live in
`V1_2_0_ROLLOUT.md`.
