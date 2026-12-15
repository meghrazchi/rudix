# Golden organization archives

Each `*.rxa` file here is a small, real organization archive (format 2.0) written by one
release. CI imports every file in this folder with the current code (validate, then apply) in
`tests/test_portability_golden_r1711.py`. An import that stops working for an old archive means a
missing upcaster or a breaking change in the archive format.

## Test-only passphrase

All golden archives are encrypted with `GOLDEN_PASSPHRASE` from
`tests/portability_golden.py`. It is a public test value, never a secret. The archives hold
generated placeholder data (one row per exported table) and must never contain real data.

## Add one per release

1. Check out the release tag (or the release branch head).
2. From `backend/`, run `.venv/bin/python scripts/make_golden_archive.py vX.Y.Z`.
3. Commit `tests/fixtures/archives/vX.Y.Z.rxa` (keep it under 200 KB).
4. Never regenerate or edit an old file: it is the proof for that release. If a later change
   needs an upcaster, add it in `app/domains/portability/upcasters.py` and keep the old file.

The "import the previous release's real image" CI job is separate operator work and is not part
of this folder.
