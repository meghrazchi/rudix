# Amazon S3 Connector

Read-only sync of the documents in one Amazon S3 bucket. Provider key: `amazon_s3`.

**Status:** built and tested against a simulated bucket, not yet against a real AWS account.

## What is synced

- Files (`cloud_file`) of one bucket, or of one folder in it: PDF, DOCX, and TXT by default; MD, CSV,
  and JSON when selected.
- Left out: other file types, empty files, files above the size limit, files in the storage classes
  `GLACIER` and `DEEP_ARCHIVE` (reading them needs a restore, which is a write), names with `.` or
  `..` as a folder, and names longer than 768 bytes including their folders.
- A file that moves to one of those archive classes is removed from Rudix by the next full pass.

## Setup at AWS

S3 has no sign-in with OAuth. Rudix uses the access key of an IAM user that can do nothing else.

1. Open [IAM users](https://console.aws.amazon.com/iam/home#/users) and create a user without
   console access.
2. Give it the policy below.
3. Create an access key for it. Temporary keys (they start with `ASIA`) are refused.

Then in Rudix, as an owner or admin:

1. Open Connectors, choose Amazon S3, and enter the key id, the secret, the region, and the bucket.
   Enter the folder, too, when the policy allows only one: the key is tried once with that listing.
2. Press Connect. Nothing is stored when AWS refuses the key.
3. On the page that opens, check the settings and start the sync.

For a new key, open the connection and choose Reconnect in its menu. Settings and documents stay. The
next sync is a full pass, because the new key may open other files.

### Least-privilege policy

The setup page has the policy for a whole bucket to copy. For the folder `handbook/` of the bucket
`EXAMPLE-BUCKET`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListOneFolder",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::EXAMPLE-BUCKET",
      "Condition": { "StringLike": { "s3:prefix": "handbook/*" } }
    },
    {
      "Sid": "ReadOneFolder",
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::EXAMPLE-BUCKET/handbook/*"
    }
  ]
}
```

- For the whole bucket, remove the `Condition` and use `arn:aws:s3:::EXAMPLE-BUCKET/*` in the
  second statement.
- For files encrypted with a customer managed KMS key, also allow `kms:Decrypt` on that one key.
- In AWS GovCloud the names start with `arn:aws-us-gov:`.
- Nothing else is needed: no `s3:ListAllMyBuckets`, no `s3:GetObjectVersion`, no write action.

| Permission | Why |
|---|---|
| `s3:ListBucket` | List the files (`ListObjectsV2`) |
| `s3:GetObject` | Read the current version of a file (`GetObject`) |

## Credential

One encrypted credential of the type `service_account` holds the key and the bucket it opens:

| Field of `service_account_json` | Meaning |
|---|---|
| `access_key_id` | Id of the access key |
| `secret_access_key` | The secret. It only signs requests and is never sent |
| `region` | Region of the bucket, for example `eu-central-1` |
| `bucket` | Name of the bucket |

## Settings

All three have a default and can be changed later. The folder is also asked for when connecting.

| Setting | Meaning |
|---|---|
| `prefix` | Folder to sync, default the whole bucket. It is always a whole folder: `hr` does not include `hr-private/` |
| `file_types` | Default `pdf`, `docx`, `txt`; also `md`, `csv`, `json` |
| `max_file_size_mb` | 1 to 100, default 25 |

## Addresses and signature

- Requests go only to `<bucket>.s3.<region>.amazonaws.com`, or to `s3.<region>.amazonaws.com/<bucket>`
  when the bucket name has a dot, which the certificate of AWS does not cover otherwise.
- The region must be in the list of the AWS documentation, and the bucket name must follow the AWS
  naming rules. There is no setting for another endpoint, so S3-compatible services do not work.
- China, the AWS European Sovereign Cloud, access points, directory buckets, and table buckets are
  not supported. A new AWS region has to be added to `REGIONS` in `config.py`.
- Every request carries an AWS Signature Version 4 made in `signing.py`. Redirects are not followed.

## Sync and deletions

- S3 offers no list of changes that this key could read, so every run lists the bucket or folder.
  Listing reads names and sizes only; unchanged files are not downloaded again.
- Change detection uses the `ETag` and the size. The `ETag` follows the content, not metadata, tags,
  or storage class. Writing the same file again can still change it (multipart uploads, SSE-KMS);
  the file is then read once more. A listing holds no version id, so versions are not used.
- New and changed files arrive with the next run.
- A deleted file disappears with the next full pass. A run that is not a full pass asks for one, so
  that is at most one run later. A renamed or moved file is a new file and a deleted one.
- Item ids are the object key in base64, because ids are written to logs and keys hold file names.
- The cursor holds the paging token of S3 and a digest of the settings, no names and no key.

## Access

**Every file is `unknown`, which is closed.** S3 has no list of people per file. Who can read is
decided by IAM policies, the bucket policy, access points, and organization rules together, for AWS
users and roles that have no verified address. The key of this connector cannot read those rules, and
a partial answer would be wrong. A bucket that is open to the internet is not reported as public
either.

So after a sync only owners, admins, and the person who made the connection can use the documents. To
share them, an administrator opens the connection to everyone in the organization
(`PUT /connectors/connections/{id}/source-access` with the policy `open`), or has it only recorded
(`record_only`), so that collections and roles decide. Use one connection per folder when folders are
meant for different people.

## Limits and errors

| Answer | Result |
|---|---|
| `503 SlowDown`, 429 | Wait 60 seconds, or `Retry-After` when it is sent (S3 does not document it) |
| Other 5xx, 408, timeout, unreadable or incomplete list | Tried again later; nothing is removed |
| Key unknown, disabled, or wrong | Asks to connect again |
| `AccessDenied` on the list or a file | Permission error that names the missing action |
| Bucket missing or in another region | Permission error; the right region is named when AWS says it |
| Paging token no longer accepted | That run fails with a permission error; the next one lists from the beginning |
| Archived, vanished, or undecryptable file | That file has no document, the run goes on |

AWS bills list and read requests and outgoing traffic to the owner of the bucket.

## What the tests cannot prove

The tests use a simulated bucket written from the AWS documentation, and check signatures with the
signer of the AWS SDK. They cannot show that real S3 accepts the requests, that the policy above is
enough for a given bucket, how it answers for an SSE-KMS file without the key permission, or how long
a paging token stays valid. The link to a file in the AWS console follows the address the console
shows; AWS does not document its form.

## Provider pages

- [ListObjectsV2](https://docs.aws.amazon.com/AmazonS3/latest/API/API_ListObjectsV2.html),
  [GetObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObject.html),
  [Object](https://docs.aws.amazon.com/AmazonS3/latest/API/API_Object.html), and
  [Error](https://docs.aws.amazon.com/AmazonS3/latest/API/API_Error.html)
- [Signature Version 4](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_sigv-create-signed-request.html)
- [Endpoints and regions](https://docs.aws.amazon.com/general/latest/gr/s3.html)
- [Virtual hosting of buckets](https://docs.aws.amazon.com/AmazonS3/latest/userguide/VirtualHosting.html)
- [Bucket names](https://docs.aws.amazon.com/AmazonS3/latest/userguide/bucketnamingrules.html) and
  [object names](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-keys.html)
- [Request rates](https://docs.aws.amazon.com/AmazonS3/latest/userguide/optimizing-performance.html)
- [Identity-based policy examples](https://docs.aws.amazon.com/AmazonS3/latest/userguide/example-policies-s3.html)
