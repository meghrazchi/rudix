# Google Cloud Storage Connector

Read-only sync of the document files of one bucket. Provider key: `google_cloud_storage`.

## What is synced

- Files (`cloud_file`) of the chosen bucket, or of one folder in it: PDF, DOCX, TXT, and MD by
  default; CSV and JSON when selected. The file name decides, because Cloud Storage does not check
  the content type of an upload.
- Left out: empty files, files over the size limit, folder markers, older versions, soft-deleted
  files, and files encrypted with a key that only the customer has (customer-supplied keys).

## Setup at Google

1. In the [Google Cloud console](https://console.cloud.google.com/apis/credentials), choose a
   project, enable the Cloud Storage JSON API, and set up the consent screen with the scope below.
2. Create an OAuth client of type **Web application** with the redirect URI
   `https://<your-domain>/api/v1/connectors/oauth/callback`.
3. Add the client to `CONNECTOR_OAUTH_CLIENTS` with `provider_key` `google_cloud_storage`. The
   client of the Google Drive connector can be used again if this scope is added to it.
4. Move an app for external users out of the status **Testing**: Google ends its sign-ins after
   seven days. Check in the console whether the scope needs a review by Google.

The account that signs in needs `storage.objects.list` and `storage.objects.get` on the bucket
(role **Storage Object Viewer**). Use an account that can read only what should be synced.
`storage.buckets.list` on the project is needed only to search buckets by project.

## Scope

| Scope | Why |
|---|---|
| `https://www.googleapis.com/auth/devstorage.read_only` | List and read files, list buckets. It cannot change anything |

The scope covers every bucket the account can read. Rudix reads only the chosen one, besides the
listing that checks a bucket name typed in the search. Offline access is requested, so a refresh
token is kept.

## Settings

| Setting | Meaning |
|---|---|
| `buckets` | Exactly one bucket. Type its full name, or a project ID to see the buckets of that project. Google cannot list all buckets of an account |
| `prefix` | Default blank: the whole bucket. A plain start of the path, as in the API: `hr/` is a folder, `hr` also matches `hr-old/` |
| `file_types` | Default `pdf`, `docx`, `txt`, `md`; also `csv`, `json` |
| `max_file_size_mb` | 1 to 100, default 25. Counted after unpacking for files stored with gzip |

## Sync and deletions

- Cloud Storage offers changes only through Pub/Sub, which needs write access to set up. Its listing
  is complete, ordered, and strongly consistent, so every run lists the bucket.
- New and changed files arrive with the next run. Deleted files disappear with that run or the one
  after it, because runs alternate between a change run and a full pass.
- `md5Hash` shows a change, else `crc32c`, else `generation`. The same content uploaded again is not
  read again, except for files under a customer-managed key, which have no checksum.
- A rename or move is a copy and a deletion in Cloud Storage: a new item, and the old one goes.
- An item id is the bucket and a digest of the path, because ids are written to logs and paths can
  name people or customers. The path is kept in memory between listing and download. After a restart
  it is found again by listing.
- The cursor holds a page token and a digest of the settings. Google's page token names the last
  file of a page.

## Access

Every file is `unknown`, which is closed: with the default policy only owners, administrators, and
the person who connected the bucket can use it. An administrator can open the connection for
everyone in the organization (`docs/22_AUTHORIZATION_SYSTEM.md`, "Source Access").

Who can read a file follows from policies of the bucket, project, folder, and organization,
conditions, deny rules, groups, and lists on single files. The read-only scope does not cover these,
and a partial answer would be wrong. A public bucket is not marked public either.

## Limits and errors

- 429, and 403 with a rate limit reason, wait for `Retry-After` if it is sent, else 30 seconds.
  408, 5xx, timeouts, redirects, and unreadable answers are retried. 401 asks for a new sign-in.
- Requests go to `storage.googleapis.com` only, and redirects are not followed. Bucket names are
  checked against Google's naming rules before they become part of an address.
- Buckets that bill the reader (Requester Pays) are refused.
- Google charges the owner of the bucket for listing and downloads, and a retrieval fee for Nearline,
  Coldline, and Archive files. A listing request is sent for about every 100 files in every run.
- Very large buckets: choose a folder. After a restart in the middle of a run, finding a path again
  means listing up to that file.
- An account that may read only a managed folder of a bucket cannot choose the bucket in the search,
  because the check lists the bucket itself.
- An organization can limit the length of Google Cloud sign-ins. The connection then has to be signed
  in again when that time is over.

## What the tests cannot prove

The tests use a simulated service and handwritten answers. They cannot show how Google words a
refused scope or a rate limit in practice, which reviews the consent screen needs, how an
organization's sign-in rules act on the refresh token, or the speed with millions of files.

## Provider pages

- [Objects: list](https://docs.cloud.google.com/storage/docs/json_api/v1/objects/list),
  [get](https://docs.cloud.google.com/storage/docs/json_api/v1/objects/get), and
  [fields](https://docs.cloud.google.com/storage/docs/json_api/v1/objects)
- [Buckets: list](https://docs.cloud.google.com/storage/docs/json_api/v1/buckets/list) and
  [naming](https://docs.cloud.google.com/storage/docs/buckets)
- [Object names](https://docs.cloud.google.com/storage/docs/objects) and
  [request addresses](https://docs.cloud.google.com/storage/docs/request-endpoints)
- [Status codes](https://docs.cloud.google.com/storage/docs/json_api/v1/status-codes),
  [retries](https://docs.cloud.google.com/storage/docs/retry-strategy), and
  [quotas](https://docs.cloud.google.com/storage/quotas)
- [Scopes](https://docs.cloud.google.com/storage/docs/oauth-scopes) and
  [OAuth 2.0](https://developers.google.com/identity/protocols/oauth2)
- [Consistency](https://docs.cloud.google.com/storage/docs/consistency) and
  [gzip files](https://docs.cloud.google.com/storage/docs/transcoding)
- [Browser addresses](https://docs.cloud.google.com/storage/docs/access-control/cookie-based-authentication)
