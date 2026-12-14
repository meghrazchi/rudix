# Custom CI evaluation datasets

Every `*.json` file here is merged with `ci/eval/default/dataset.json` by
`ci/scripts/eval_bootstrap.py`. Copy `example.json.sample` to a `.json` file to start; the
format is in `ci/eval/README.md`. `*.sample` and other non-JSON files are not loaded.
