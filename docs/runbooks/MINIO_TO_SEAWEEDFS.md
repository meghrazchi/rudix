# Move the files from MinIO to SeaweedFS

For installations that ran Rudix with MinIO (up to 1.9). Rudix no longer contains MinIO
([ADR 0003](../adr/0003-remove-minio-neutral-storage-names.md)), so step 4 starts the old storage
once, in the version you ran, only to copy the files. New installations need nothing from this page.

- The copy never writes or deletes at the source: the MinIO volume `minio_data` stays as it is.
- It can be stopped and started again; finished files are skipped.
- Rudix is off while the files are copied. Plan for the time your disk and CPU need to read all
  files twice and write them once; the dry run shows how many files and bytes there are.
- Until the files are copied, Rudix does not start with an empty store: the job
  `seaweedfs-init` stops with "STOPPED" and nothing is changed.

To move to AWS S3 or another store instead of SeaweedFS, set it up as in
[INSTALL.md, "Other S3 storage"](../INSTALL.md#other-s3-storage). The steps are the same, without
SeaweedFS in step 5.

Your env file does not have to change for this: the names `MINIO_*` still work
([table](../10_DEPLOYMENT_DOCKER.md#names-up-to-19)).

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
P=$(docker compose -f $F config | sed -n 's/^name: //p')   # the name of the Compose project
docker volume inspect "${P}_minio_data" --format '{{.Name}}'   # must print the old volume
```

If the last command fails, stop: the old files are in another project or on another machine.
`docker volume ls | grep minio` shows the volumes that exist; set `P` to the part before
`_minio_data`. Use the same terminal for all steps, they share these variables.

1. **Get the new version on the machine.**
   - Local: `git pull`, then `docker compose -f $F build api`.
   - Server: start the normal deploy once. It copies the new files and then stops at
     `seaweedfs-init`, as described above. Do not run `docker compose up` by hand yet.
   - Do not use `--remove-orphans` before step 4: the old MinIO container tells its version.
2. **Make a backup** and check that it is fresh
   ([BACKUP_AND_RESTORE.md](./BACKUP_AND_RESTORE.md)). You need a free disk of at least the size
   of the files, because both copies exist for a while.
3. **Stop everything that writes files.** Name the services that exist in your installation:

   ```bash
   docker compose -f $F stop api beat worker-ingest worker-graph worker-sync worker-eval worker-default
   docker compose -f $F stop api beat worker   # local installation
   ```

4. **Start the old storage for the copy**, with the image and the keys of the old container:

   ```bash
   OLD=$(docker ps -aq --filter "label=com.docker.compose.project=$P" \
     --filter label=com.docker.compose.service=minio | head -n 1)
   IMAGE=$(docker inspect --format '{{.Image}}' "$OLD")
   (umask 077; docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$OLD" |
     grep '^MINIO_ROOT_' > minio-source.env)
   docker stop "$OLD"
   docker run -d --name rudix-minio-source --user 0:0 --network "${P}_default" \
     --env-file minio-source.env -v "${P}_minio_data:/data" "$IMAGE" server /data
   rm minio-source.env
   docker logs rudix-minio-source
   ```

   When `OLD` is empty, the old container was removed; the volume is still there. Set `IMAGE` to
   the version that ran last: the value of `MINIO_IMAGE` in your old env file, or the one that
   `docker image ls | grep minio` shows. Do not take a newer one. Write the two lines
   `MINIO_ROOT_USER=...` and `MINIO_ROOT_PASSWORD=...` with your old values to
   `minio-source.env` yourself, and start at `docker run`.

   Never let two containers use the old volume at the same time.
5. **Start SeaweedFS and create the bucket.** The variable is set for this one command only:

   ```bash
   docker compose -f $F up -d --wait seaweedfs
   docker compose -f $F run --rm --no-deps -e MINIO_DATA_MIGRATED=true seaweedfs-init
   ```

6. **Look first.** Counts files and bytes, writes nothing:

   ```bash
   docker compose -f $F run --rm --no-deps api \
     python scripts/storage_copy.py --source-endpoint http://rudix-minio-source:9000 --dry-run
   ```

7. **Copy.** After an interruption run the same command again:

   ```bash
   docker compose -f $F run --rm --no-deps api \
     python scripts/storage_copy.py --source-endpoint http://rudix-minio-source:9000
   ```

8. **Check.** Reads both stores completely and compares SHA-256:

   ```bash
   docker compose -f $F run --rm --no-deps api \
     python scripts/storage_copy.py --source-endpoint http://rudix-minio-source:9000 --check
   ```

   Go on only when the command exits with 0, `failed` is 0, and `verified` equals
   `source_objects`. Otherwise add `--report /tmp/failed.jsonl` and mount a directory there to
   get the keys; keep that file private.
9. **Confirm and start.** Set `MINIO_DATA_MIGRATED=true` in `.env` (on a server: in the secret
   `PRODUCTION_ENV_FILE` or `STAGING_ENV_FILE`) and start or deploy as usual.
10. **Stop the old storage:** `docker rm -f rudix-minio-source`. This removes the container, not
    the volume with the files.
11. **Later**, when you are sure and a backup of the new store exists, delete the old volume by
    hand. This cannot be undone. Rudix never does it. Do not wait for months: the old volume
    still holds the files that people delete in Rudix after the move.

Notes:

- The copy uses the application's keys (`OBJECT_STORAGE_ACCESS_KEY` and `..._SECRET_KEY`, or their
  names up to 1.9) for both stores. When the old store has other keys, pass
  `STORAGE_COPY_SOURCE_ACCESS_KEY` and `STORAGE_COPY_SOURCE_SECRET_KEY` as environment variables
  (`run -e NAME`, without the value, takes it from your shell).
- Keep the bucket name. Every document stores it.
- To shorten the downtime, copy a first time while Rudix still runs on MinIO: do step 5, then steps
  6 and 7 with `--source-endpoint http://minio:9000`, which is the old container. Then do steps 3
  and 4, and step 7 again with `--remove-stale`. Without that flag, files that users deleted in between
  would come back in the new store.
- Current versions are copied. Old versions of a bucket with versioning stay in MinIO.

## Verification

- `GET /api/v1/ready` answers `200`.
- A document from before the move opens and downloads; a new upload becomes `indexed`.
- The next `objects` backup is complete.

## Rollback

The old files are still in the volume. Which way back fits depends on two questions: were new files
uploaded since the move, and do you go back to the old release?

**New files were uploaded:** copy them back first, with Rudix stopped, SeaweedFS on, and the old
storage started as in step 4 (after step 10 there is no old container, so use the paragraph "When
`OLD` is empty"):

```bash
docker compose -f $F run --rm --no-deps api python scripts/storage_copy.py \
  --source-endpoint http://seaweedfs:8333 --target-endpoint http://rudix-minio-source:9000
```

Then run it again with `--check`. Files that were deleted in Rudix since the move are still in the
MinIO volume; nothing in Rudix refers to them.

**Back to a release up to 1.9:** remove `rudix-minio-source` and deploy that release with its own
Compose file. It starts MinIO on the same volume and reads only the names `MINIO_*`, so keep them in
the env file until you are sure.

**Stay on this release for now, with the old storage:** let the container of step 4 run and restart
by itself, and name it as other storage in the env file:

```bash
docker update --restart unless-stopped rudix-minio-source
```

```env
OBJECT_STORAGE_ENDPOINT=http://rudix-minio-source:9000
```

This is a way to get back to work, not a supported setup: Rudix does not update or watch that
container.
