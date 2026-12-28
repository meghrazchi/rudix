# ADR 0003: MinIO is removed, storage settings have neutral names

- `Status`: Accepted
- `Date`: 2026-12-28
- `Decided by`: product owner (remove MinIO), implementation team (details)
- `Supersedes`: points 5 and 7 of [ADR 0002](./0002-seaweedfs-object-storage.md), and the choice
  "stay on MinIO" in its point 6
- `Runbook`: [../runbooks/MINIO_TO_SEAWEEDFS.md](../runbooks/MINIO_TO_SEAWEEDFS.md)

## Context

ADR 0002 made SeaweedFS the bundled storage and kept MinIO as an optional Compose profile, with
all settings still named `MINIO_*`. SeaweedFS works, so the owner asked to remove MinIO.

## Decision

1. **Rudix ships no MinIO.** The Compose service, its profile `minio`, and `MINIO_IMAGE` are
   gone. Any other S3 store stays possible through `OBJECT_STORAGE_ENDPOINT`.
2. **Neutral names.** `MINIO_<NAME>` is now `OBJECT_STORAGE_<NAME>`, in the settings, the Compose
   files, the scripts, and the code. The table is in
   [docs/10](../10_DEPLOYMENT_DOCKER.md#names-up-to-19).
3. **The old names keep working** for at least one more minor release. The new name wins when both
   have a value; an empty value does not count. This holds setting by setting.
4. **`OBJECT_STORAGE_ENDPOINT` has one meaning:** the address of a store other than the bundled
   one. Compose fills in SeaweedFS when it is not set. An old `MINIO_ENDPOINT` never changes the
   address inside the containers, because it may still name the removed MinIO host. Programs that
   run outside Docker default to `http://localhost:9000`; staging and production refuse to start
   without an address.
5. **`GET /ready` reports `object_storage`.** The key `minio` stays as a deprecated copy, also in
   `failed_dependencies` and `rudix_dependency_readiness`.
   `READINESS_REQUIRED_DEPENDENCIES=minio` means the same as `object_storage`.
6. **Old files stay safe.** The volume `minio_data` stays declared and is never deleted.
   `seaweedfs-init` still stops while it holds files that nobody confirmed. The copy script, its
   runbook, and the CI test that copies from a real MinIO stay. The runbook starts the old
   storage once with `docker run`, in the version that the operator ran before.

## What goes later

These parts exist only for installations that come from 1.9 or earlier: the old names, the key
`minio` in `/ready`, the check in `seaweedfs-init` with `MINIO_DATA_MIGRATED` and the volume
`minio_data`, `scripts/storage_copy.py` with its runbook, and the MinIO step in
`backend-postgres.yml`. They can go when both are true:

- one minor release with this change has been out, and
- the operators of all known installations have copied their files or confirmed that they are not
  needed.

## Alternatives

| Alternative | Why not |
|---|---|
| Keep the profile `minio` | The owner decided against it, and it is a second store to maintain |
| Rename without the old names | Every installation would have to change its secrets on the day of the upgrade |
| Remove the check and the copy too | Installations that did not copy yet would start with an empty store |

## Consequences

- Nobody has to change an env file or a secret for this release.
- An image from before this change reads only the old names. Keep `MINIO_*` in the env file until
  a rollback to such an image is no longer planned. For that case Compose also passes the address
  as `MINIO_ENDPOINT`.
- The development default for keys is `storageadmin` instead of `minioadmin`. Staging and
  production refuse both.
