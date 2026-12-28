# Move the files from MinIO to SeaweedFS

For installations that ran Rudix with MinIO. New installations need nothing from this page.

- The copy never writes or deletes at the source: the MinIO volume `minio_data` stays as it is.
- It can be stopped and started again; finished files are skipped.
- Rudix is off while the files are copied. Plan for the time your disk and CPU need to read all
  files twice and write them once; the dry run shows how many files and bytes there are.
- Until the files are copied, Rudix does not start with an empty store: the job
  `seaweedfs-init` stops with "STOPPED" and nothing is changed.

You do not have to move. To stay on MinIO or to use AWS S3, see
[INSTALL.md, "Other S3 storage"](../INSTALL.md#other-s3-storage). Moving to AWS S3 uses the same
steps with `--target-endpoint`.

## Detection

- `docker compose up` or a deploy fails, and `docker compose logs seaweedfs-init` says that the
  MinIO volume still holds files. On a deployed server this happens before the database
  migrations; the containers of the old version keep running.

## Decision owner

The platform owner decides on the maintenance window. The on-call engineer runs the steps.

## Steps

Run the commands in the directory of the Compose file. `$F` is its name: `docker-compose.yml` for
a local installation, `docker-compose.production.yml` or `docker-compose.staging.yml` on a server.

```bash
F=docker-compose.production.yml
```

1. **Get the new version on the machine.**
   - Local: `git pull`, then `docker compose -f $F build api`.
   - Server: start the normal deploy once. It copies the new files and then stops at
     `seaweedfs-init`, as described above. Do not run `docker compose up` by hand yet.
     In production `MINIO_IMAGE` stays in the env file, with the pinned version that runs now.
2. **Make a backup** and check that it is fresh
   ([BACKUP_AND_RESTORE.md](./BACKUP_AND_RESTORE.md)). You need a free disk of at least the size
   of the files, because both copies exist for a while.
3. **Stop everything that writes files.** Name the services that exist in your installation:

   ```bash
   docker compose -f $F stop api beat worker-ingest worker-graph worker-sync worker-eval worker-default
   docker compose -f $F stop api beat worker   # local installation
   ```

4. **Start both stores and create the bucket.** The variable is set for this one command only:

   ```bash
   docker compose -f $F --profile minio up -d --wait minio
   docker compose -f $F up -d --wait seaweedfs
   docker compose -f $F run --rm --no-deps -e MINIO_DATA_MIGRATED=true seaweedfs-init
   ```

5. **Look first.** Counts files and bytes, writes nothing:

   ```bash
   docker compose -f $F run --rm --no-deps api \
     python scripts/storage_copy.py --source-endpoint http://minio:9000 --dry-run
   ```

6. **Copy.** After an interruption run the same command again:

   ```bash
   docker compose -f $F run --rm --no-deps api \
     python scripts/storage_copy.py --source-endpoint http://minio:9000
   ```

7. **Check.** Reads both stores completely and compares SHA-256:

   ```bash
   docker compose -f $F run --rm --no-deps api \
     python scripts/storage_copy.py --source-endpoint http://minio:9000 --check
   ```

   Go on only when the command exits with 0, `failed` is 0, and `verified` equals
   `source_objects`. Otherwise add `--report /tmp/failed.jsonl` and mount a directory there to
   get the keys; keep that file private.
8. **Confirm and start.** Set `MINIO_DATA_MIGRATED=true` in `.env` (on a server: in the secret
   `PRODUCTION_ENV_FILE` or `STAGING_ENV_FILE`) and start or deploy as usual.
9. **Stop MinIO:** `docker compose -f $F --profile minio stop minio`.
10. **Later**, when you are sure and a backup of the new store exists, delete the old volume by
    hand. This cannot be undone. Rudix never does it. Do not wait for months: the old volume
    still holds the files that people delete in Rudix after the move.

Notes:

- The keys of both stores are `MINIO_ACCESS_KEY` and `MINIO_SECRET_KEY`. When they differ, pass
  `STORAGE_COPY_SOURCE_ACCESS_KEY` and `STORAGE_COPY_SOURCE_SECRET_KEY` as environment variables
  (`run -e NAME`, without the value, takes it from your shell).
- Keep the bucket name. Every document stores it.
- To shorten the downtime, run steps 4 to 6 while Rudix still runs on MinIO, then stop Rudix and
  run step 6 again with `--remove-stale`. Without that flag, files that users deleted in between
  would come back in the new store.
- Current versions are copied. Old versions of a bucket with versioning stay in MinIO.

## Verification

- `GET /api/v1/ready` answers `200`.
- A document from before the move opens and downloads; a new upload becomes `indexed`.
- The next `objects` backup is complete.

## Rollback

Before new files were uploaded: set `OBJECT_STORAGE_ENDPOINT=http://minio:9000`, add `minio` to
`COMPOSE_PROFILES`, and start again. The release workflow writes `COMPOSE_PROFILES` itself for
servers; add `minio` to `TF_VAR_compose_profiles` there.

After new files were uploaded, copy them back first, with Rudix stopped and both stores on:

```bash
docker compose -f $F run --rm --no-deps api python scripts/storage_copy.py \
  --source-endpoint http://seaweedfs:8333 --target-endpoint http://minio:9000
```

Then run it with `--check` and change the setting as above. Files that were deleted in Rudix
since the move are still in the MinIO volume; nothing in Rudix refers to them.

A rollback to a release before this change uses its own Compose file with MinIO and needs the
same copy back.
