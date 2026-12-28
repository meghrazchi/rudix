# ADR 0002: SeaweedFS as the bundled object storage

- `Status`: Accepted; points 5 and 7 and the choice "stay on MinIO" superseded by
  [ADR 0003](./0003-remove-minio-neutral-storage-names.md)
- `Date`: 2026-12-28
- `Decided by`: product owner (replace MinIO with SeaweedFS), implementation team (details)
- `Runbook`: [../runbooks/MINIO_TO_SEAWEEDFS.md](../runbooks/MINIO_TO_SEAWEEDFS.md)

## Context

Rudix keeps every uploaded file, avatar, and export archive in an S3 bucket. Up to 1.9 the
Compose files ran MinIO from an image that was not pinned by default (`:latest`). MinIO is under
the GNU AGPL v3; SeaweedFS is under the Apache License 2.0, which sets fewer conditions for
people who run or pass on Rudix. The product owner asked for SeaweedFS.

Rudix itself speaks only S3 (`boto3` in the backend, an S3 client in `services/docproc`), so
the store can change without a change of the application.

## Decision

1. **The Compose files run SeaweedFS 4.59**, pinned by tag and digest. Its licence is the
   Apache License 2.0.
2. **One node, one container.** Master, volume server, filer, and S3 gateway run in one
   process. Only S3 (8333) and metrics (9327) listen on the internal network; the parts without
   a login listen on the container's loopback. Nothing is published on the host, except S3 on
   `127.0.0.1:9000` in development.
3. **Identities come from the environment.** The start script writes them to a memory file
   system: an administrator, and optional identities limited to one bucket for the application,
   docproc, and backup jobs. SeaweedFS without identities serves everyone, so the container
   refuses to start without them, and with the development secret outside development. The setup
   job proves that unsigned requests are refused.
4. **Uploads are written through to the disk** (`fsync` for the bucket), because Rudix records
   a file as stored when the upload is answered.
5. **The `MINIO_*` settings keep their names.** They configure any S3 store. Every
   installation, secret store, and Helm values file uses them, and a second set of names would
   add precedence rules without a gain. New settings have neutral names (`OBJECT_STORAGE_*`) or
   name the product they configure (`SEAWEEDFS_*`). The key `minio` in `GET /ready` stays too.
6. **Nobody is moved silently.** When the old MinIO volume still holds files, the setup job
   stops the start and names the choices: copy the files, stay on MinIO, or confirm that they
   are not needed. The copy is verified by hash and never deletes at the source.
7. **Other S3 stores stay possible**: MinIO as the Compose profile `minio`, AWS S3 and others
   through `OBJECT_STORAGE_ENDPOINT`. The Helm chart runs no store and does not change.

## Alternatives

| Alternative | Why not |
|---|---|
| Stay on MinIO | The owner decided against it. It stays available as a profile |
| Garage | AGPL v3, the same licence question, and no object versioning |
| Ceph with its S3 gateway | Needs several services and more memory than the rest of Rudix together |
| Only a managed store (AWS S3) | Rudix must run on one machine without outside accounts. It is the better choice for large installations and is supported |
| Neutral names for all settings now | Every installation would have to change its secrets for no new function |

## Consequences

- The behaviour that Rudix uses is tested against a real SeaweedFS in CI
  (`backend/tests/test_object_storage_live.py`, workflow `backend-postgres.yml`, job
  `object-storage`). An upgrade of SeaweedFS is a change of the pinned digest plus that job.
- Operators of existing installations copy their files once, with downtime.
- There is no web console, and the `mc` tool is gone. Any S3 client works instead.
- A deleted file leaves the disk when SeaweedFS compacts its volumes, not at once.
- SeaweedFS has no server-side encryption here. Disk encryption is the operator's task, and
  backups stay encrypted by Rudix before they leave the host.
- One node has no copy of its data. Backups matter as before; larger installations use a
  managed store or a SeaweedFS cluster that they run themselves.

The details for operators are in [docs/10, "Object storage"](../10_DEPLOYMENT_DOCKER.md#object-storage).
