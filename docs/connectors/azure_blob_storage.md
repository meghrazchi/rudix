# Azure Blob Storage Connector

Read-only sync of the documents in chosen containers of one storage account. Provider key:
`azure_blob_storage`.

**Status:** built and tested against a simulated account, not yet against a real one.

## What is synced

- Files (`cloud_file`) of the chosen containers, or of one folder in them: PDF, DOCX, TXT, and MD by
  default; CSV and JSON when selected. The file name decides, because Azure does not check the content
  type of an upload.
- Only the current version of a file. Snapshots, older versions, and soft-deleted files are not asked for.
- Left out: other file types, empty files, files above the size limit, folder entries of accounts with
  a hierarchical namespace, files in the archive tier (reading them needs a rehydration, which is a
  write), files under a customer-provided key, names with `.` or `..` as a folder, and system
  containers such as `$web` and `$logs`.
- A file that moves to the archive tier is removed from Rudix by the next full pass. After it is
  rehydrated it is listed again.

## Sign-in: a read-only SAS URL

Rudix asks for a SAS URL (shared access signature), not for a sign-in with Microsoft Entra:

- The only delegated permission of Azure Storage is `user_impersonation`. It lets an app do everything
  the person may do, in every storage account. Rudix could not see or limit that, and would keep a
  refresh token for it.
- A SAS says itself what it opens, and Azure signs that. Rudix reads it and refuses a SAS that can do
  anything besides Read and List, before the first request.

Rudix never asks for the account key, and the form does not accept one or a connection string.

### Setup at Azure

1. Open [Storage accounts](https://portal.azure.com/#browse/Microsoft.Storage%2FStorageAccounts), the
   account, **Containers**, and the menu of the container. Choose **Generate SAS**.
2. Choose the signing method (see below) and only the permissions **Read** and **List**.
3. Set an expiry date. Allow HTTPS only, and the outgoing IP address of Rudix if it is fixed.
4. Generate, and copy the **Blob SAS URL**. Azure shows it once.

Then in Rudix, as an owner or admin: open Connectors, choose Azure Blob Storage, paste the URL, and
choose the containers. Nothing is stored when Azure refuses the SAS.

| Signing method | How long it lasts |
|---|---|
| Account key | As long as you set it. Only a new account key ends it earlier. Refused by accounts that disallow Shared Key |
| User delegation key | At most seven days. The person who makes it needs **Storage Blob Data Reader** and the right to get a user delegation key |

**A SAS does not renew itself.** Owners and admins get a notice before it ends
(`CONNECTOR_KEY_EXPIRY_NOTICE_DAYS`, three days). When it expires, syncs stop, the connection asks for a new sign-in, and
documents stay as they are. Choose Reconnect and paste a new SAS URL. The next sync is a full pass.

### Several containers

A SAS of a container opens only that one. For several containers in one connection, create a SAS under
**Shared access signature** of the storage account, with the service **Blob** only, the resource types
**Service**, **Container**, and **Object**, and the permissions **Read** and **List**. Copy the Blob
service SAS URL. It opens every container of the account, so prefer one connection per container when
other containers hold something else.

### What is refused

| SAS | Why |
|---|---|
| Any permission besides `r` and `l` | It could write, delete, or change more than Rudix needs |
| With a stored access policy (`si`) | Its permissions are kept in Azure and cannot be checked |
| For a file or a folder (`sr=b`, `sr=d`) | Use a container and the setting Folder |
| For queues, tables, or file shares, too | More than needed |
| With parameters Rudix does not know, or one twice | They could change the requests |

## Settings

| Setting | Meaning |
|---|---|
| `containers` | 1 to 50 containers, chosen from a list |
| `prefix` | Folder to sync in each container, default everything. Always a whole folder: `hr` does not include `hr-private/` |
| `file_types` | Default `pdf`, `docx`, `txt`, `md`; also `csv`, `json` |
| `max_file_size_mb` | 1 to 100, default 25. Counted after unpacking for files stored with gzip |

## Addresses

- Requests go only to the host in the SAS URL. It must be `<account>.blob.core.windows.net`,
  `.blob.core.usgovcloudapi.net` (US Government), `.blob.core.chinacloudapi.cn` (China), or
  `<account>.z<N>.blob.storage.azure.net` (DNS zone endpoints), and the account name must follow the
  Azure rules. Own domains, `dfs` addresses, and secondary endpoints are refused.
- Redirects are not followed. Every request is a GET.
- Azure takes a SAS only in the address. Rudix adds it after error tracking has noted the request.
  Traces and logs do not hold it: the exporter keeps no addresses, and httpx does not log them. A
  proxy that opens HTTPS would see it.

## Sync and deletions

- The change feed of Azure is off by default and lies in a system container, so every run lists the
  containers. Unchanged files are not downloaded again.
- The `ETag` shows a change. A new access tier or new tags do not change it. An upload of the same
  content does, and new metadata may; the file is then read once more.
- New and changed files arrive with the next run. A deleted file disappears with the next full pass,
  at most one run later. A renamed or moved file is a new file and a deleted one.
- An item id is the container and a digest of the path, because ids are written to logs. The path is
  kept with the stored item, and a download uses it only when its digest is the one of the id.
- The cursor holds the number of the container, the marker of Azure, and a digest of the settings. The
  marker of Azure can name the next file.

## Access

**Every file is `unknown`, which is closed.** Who can read is decided by Azure roles and their
conditions, access lists of folders, account keys, and SAS together. A read-only SAS cannot read the
roles, and a partial answer would be wrong. A container that is open to the internet is not reported
as public either.

So after a sync only owners, admins, and the person who made the connection can use the documents. An
administrator can open the connection to everyone in the organization
(`docs/22_AUTHORIZATION_SYSTEM.md`, "Source Access"). Use one connection per container when containers
are meant for different people.

## Limits and errors

| Answer | Result |
|---|---|
| `503 ServerBusy`, 429 | Wait 30 seconds, or `Retry-After` when it is sent (Azure does not document it) |
| Other 5xx, 408, redirect, timeout, unreadable or incomplete list | Tried again later; nothing is removed |
| `AuthenticationFailed`, 401, or an expired SAS | Asks to connect again |
| Shared Key is not allowed in the account | Asks for a SAS made with a user delegation key |
| Other 403 on a list | Permission error that names permissions, IP addresses, and network rules |
| Container missing, disabled, or being deleted | Permission error for the whole connection until it is taken out of the settings |
| Archived, vanished, or undecryptable file | That file has no document, the run goes on |

Azure bills list and read requests, outgoing traffic, and a retrieval fee for the cool and cold tiers
to the owner of the account. For very large containers choose a folder, because every run lists all of it.

## What the tests cannot prove

The tests use a simulated account written from the Microsoft documentation, which checks the signature
as documented. They cannot show that real Azure accepts the requests, the exact wording of errors for
blocked networks and refused keys (`KeyBasedAuthenticationNotPermitted` is not in the list of common
error codes), how long a marker stays valid, or what the portal puts into a SAS URL in the future. A
new parameter would be refused until it is added to `sas.py`.

## Provider pages

- [List Blobs](https://learn.microsoft.com/en-us/rest/api/storageservices/list-blobs),
  [List Containers](https://learn.microsoft.com/en-us/rest/api/storageservices/list-containers2), and
  [Get Blob](https://learn.microsoft.com/en-us/rest/api/storageservices/get-blob)
- [Service SAS](https://learn.microsoft.com/en-us/rest/api/storageservices/create-service-sas),
  [account SAS](https://learn.microsoft.com/en-us/rest/api/storageservices/create-account-sas), and
  [user delegation SAS](https://learn.microsoft.com/en-us/rest/api/storageservices/create-user-delegation-sas)
- [Sign-in with Microsoft Entra and its one delegated scope](https://learn.microsoft.com/en-us/rest/api/storageservices/authorize-with-azure-active-directory)
- [Create a SAS in the portal](https://learn.microsoft.com/en-us/azure/ai-services/translator/document-translation/how-to-guides/create-sas-tokens)
- [Disallow Shared Key](https://learn.microsoft.com/en-us/azure/storage/common/shared-key-authorization-prevent)
- [Error format](https://learn.microsoft.com/en-us/rest/api/storageservices/status-and-error-codes2),
  [common error codes](https://learn.microsoft.com/en-us/rest/api/storageservices/common-rest-api-error-codes), and
  [blob error codes](https://learn.microsoft.com/en-us/rest/api/storageservices/blob-service-error-codes)
- [Versions](https://learn.microsoft.com/en-us/rest/api/storageservices/versioning-for-the-azure-storage-services)
- [Names](https://learn.microsoft.com/en-us/rest/api/storageservices/naming-and-referencing-containers--blobs--and-metadata) and
  [endpoints](https://learn.microsoft.com/en-us/azure/storage/common/storage-account-overview)
- [Set Blob Tier](https://learn.microsoft.com/en-us/rest/api/storageservices/set-blob-tier)
