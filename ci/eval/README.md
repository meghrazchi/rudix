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
  stable: renaming a key deletes the old question and creates a new one. Keys, and document
  filenames, must be unique across every loaded file; a duplicate fails the run and names both
  files.
- `question` (required).
- `expected_answer`: `null` (or omitted) means the answer is not in the documents and the
  system should say so: a refusal case, scored by refusal accuracy. Keep refusal cases below
  the gate's `not_found_rate_max` share of all questions, since a correct refusal counts as
  not found.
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
version snapshot) only when the bootstrap changed something.

## Using your own set or gate instead

Set the `ACCURACY_EVAL_SET_ID` or `QUALITY_GATE_ID` secret to use an existing set or gate as
is; the bootstrap then does not create it or sync its documents and questions. The repository
variables `ACCURACY_EVAL_SET_NAME` and `QUALITY_GATE_NAME` rename the managed ones.
