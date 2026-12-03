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

## Not-found threshold calibration (R12-10)

Status: not calibrated. `calibrate_not_found_threshold` (backend
`app/domains/chat/services/not_found_calibration.py`) takes the pre-generation confidence score
and the answerable flag of each evaluation question and returns the threshold with the best
refusal accuracy, plus the accuracy at the current threshold. Run it on the measured evaluation
set (R12-11) and record the sets, the chosen value, and both accuracies here before setting a
profile's `not_found_threshold`. No value is recorded yet.
