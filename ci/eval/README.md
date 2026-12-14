# CI evaluation dataset

`ci/scripts/eval_bootstrap.py` reads this folder before every nightly accuracy run
(`.github/workflows/accuracy-eval.yml`) and keeps a managed evaluation set and quality gate in
the CI service account's organisation in step with it. Setup, secrets and scopes:
`docs/14_GITHUB_ACTIONS_CI_CD_PIPELINE.md` ("Evaluation and quality gates"). Behavior in
detail: `docs/12_EVALUATION_AND_MONITORING.md` ("CI evaluation dataset").

```text
ci/eval/
  default/manifest.json      set and gate names, descriptions, gate thresholds
  default/dataset.json       default documents and questions
  default/documents/         fictional "Example Co" documents (.txt)
  custom/*.json              your datasets, merged with the default (same format)
  custom/example.json.sample a format example; *.sample files are not loaded
```

## Dataset file format

```json
{
  "documents": [
    {"key": "example-returns-policy", "path": "documents/example-returns-policy.txt"}
  ],
  "questions": [
    {
      "key": "example-refund-window",
      "question": "How many days do customers have to request a refund?",
      "expected_answer": "30 days from delivery.",
      "document": "example-returns-policy",
      "expected_page_number": null,
      "difficulty": "easy",
      "tags": ["support"],
      "question_language": "en",
      "expected_answer_language": null
    }
  ]
}
```

- `key` (required, questions and documents): lowercase letters, digits, `.`, `_`, `-`, at most
  64 characters. It identifies the question in the managed set (`metadata.ci_key`), so keep it
  stable: renaming a key deletes the old question and creates a new one, and a deleted or
  re-created question loses its past per-question results (edits to a kept key are applied in
  place where the API allows, so its history stays). Keys, and document
  filenames, must be unique across every loaded file; a duplicate fails the run and names both
  files.
- `question` (required).
- `expected_answer`: `null` (or omitted) means the answer is not in the documents and the
  system should say so: a refusal case, scored by refusal accuracy. A correct refusal counts
  as not found, so refusals use up the gate's `not_found_rate_max`; see "Gate thresholds".
- `document`: key of the document that holds the answer (any loaded dataset's document),
  used for retrieval hit rate. Omit it for refusal cases.
- `expected_page_number`: only for paged documents (PDF); leave it out for `.txt`.
- `difficulty`: `easy`, `medium` or `hard`. `question_language`, `expected_answer_language`:
  `en`, `de`, `es` or `fr`. `tags`: free strings; the bootstrap adds `ci-managed`.
- Unknown fields are an error, so typos fail loudly.
- Documents: `.txt`, `.pdf` or `.docx`, 1 byte to 5 MiB, with paths relative to the dataset
  file and inside its folder. Use only public, made-up content: no real people, companies,
  customer data or secrets.

## Questions added in the UI

Questions you add to the managed set in the UI are kept: the bootstrap only creates, updates
and deletes questions whose metadata has `ci_key`. Questions from these files are kept equal
to the files, so edit them here, not in the UI. A question removed from the files is deleted
from the set. Runs always use the set's current questions; the set is re-published (a new
version snapshot) only when the bootstrap changed a question or the set is still a draft. A
changed set description is updated in place and does not re-publish.

## Gate thresholds

The managed gate is created with the `nightly` thresholds of
`ci/config/accuracy_eval_thresholds.yml` (without `safety_pass_rate_min`; the nightly run has
no safety run), with one documented delta: `not_found_rate_max`. The nightly 10% allowance
is meant for answerable questions, but every correct refusal also counts as not found, so
the managed value is `(refusals + 0.10 * answerable) / all questions`, rounded up to two
decimals: 0.25 for the default set (51 answerable, 10 refusals). That leaves room for about
five false not-founds, and one missed refusal still meets `refusal_accuracy_score_min` (0.9).
`backend/tests/test_eval_dataset.py` recomputes the value and requires room for at least two
false not-founds; update the manifest when you change the default set. The gate is created
once and never changed, so custom questions do not move it; tune it in the UI if your custom
set shifts the ratio.

## Documents

Documents are matched by filename and the tag `ci-eval-sha256:<hash>` of their content. A
changed document is uploaded again; once the new version is indexed, the bootstrap deletes
the older versions: documents with the same filename whose tags include a
`ci-eval-sha256:` tag with another hash. Documents without such a tag (uploaded by hand) are
never deleted. Uploading and deleting need the documents key (`documents:write`, on an API key
of a user; see docs/14). When the delete is refused, the run only warns and lists the document
IDs; delete them in **Documents**.

## Use a dedicated organisation

Run CI in its own organisation (for example `ci-eval` on staging). The managed set is scored
against everything the organisation has indexed, so other documents there can change the
answers and the retrieval hit rate, and real users' documents would be searched by CI runs.
A dedicated organisation keeps the corpus equal to the dataset.

## Using your own set or gate instead

Set the `ACCURACY_EVAL_SET_ID` or `QUALITY_GATE_ID` secret to use an existing set or gate as
is. With both set, the bootstrap sends no request at all, so a token with only
`evaluations:run` and `quality_gates:run` keeps working as before. With only one set, the
other one is managed (it needs `evaluations:manage`; the dataset documents are synced only
when the set is managed). The repository variables `ACCURACY_EVAL_SET_NAME` and
`QUALITY_GATE_NAME` rename the managed ones.
