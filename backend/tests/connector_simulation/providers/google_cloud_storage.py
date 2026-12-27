"""A Google Cloud project with a chosen bucket and another one."""
# ruff: noqa: RUF012

from __future__ import annotations

import base64
import hashlib
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://docs.cloud.google.com/storage/docs"
_READ = "https://www.googleapis.com/auth/devstorage.read_only"
_LIST_FIELDS = "kind,nextPageToken,items("
# Fields of the object resource (json_api/v1/objects).
_OBJECT_FIELDS = {
    *("name", "bucket", "generation", "metageneration", "contentType", "size", "md5Hash"),
    *("crc32c", "etag", "timeCreated", "updated", "storageClass", "customerEncryption"),
}


def _error(status: int, reason: str, **headers: str) -> Answer:
    entry = {"domain": "global", "reason": reason, "message": "simulated"}
    body = {"error": {"errors": [entry], "code": status, "message": "simulated"}}
    return Answer(status, json=body, headers=headers)


class GoogleCloudStorage(Service):
    key = "google_cloud_storage"
    docs = (
        f"{_DOCS}/json_api/v1/objects",
        f"{_DOCS}/json_api/v1/objects/list",
        f"{_DOCS}/json_api/v1/objects/get",
        f"{_DOCS}/json_api/v1/buckets/list",
        f"{_DOCS}/json_api/v1/status-codes",
        f"{_DOCS}/request-endpoints",
        f"{_DOCS}/objects",
    )
    sign_in = SignIn(
        docs=(
            "https://developers.google.com/identity/protocols/oauth2/web-server",
            f"{_DOCS}/oauth-scopes",
        ),
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        scopes=(_READ,),
        authorize_extra={"access_type": "offline", "prompt": "consent"},
        refresh_extra=("scope",),
        rotates=False,
        omits_refresh=True,
        revoke=Revoke("POST", "https://oauth2.googleapis.com/revoke", "form"),
        answer=lambda: {"scope": _READ},
    )
    api_hosts = frozenset({"storage.googleapis.com"})
    # Six objects below the chosen prefix, two for each request.
    pages = 3
    main_route = "objects"
    # There is no list of changes: what is gone shows in the full pass that follows a delta.
    # A rename or a move is a copy and a deletion.
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.second,
        "move": Arrives.second,
        "delete": Arrives.second,
    }
    unsupported = {
        "access_lost": "the connector does not know who may open a file; every file stays closed"
    }

    def seed(self) -> None:
        self.bucket, self.other = f"files-{self.name}", f"other-{self.name}"
        self.settings = {"buckets": [self.bucket], "prefix": "docs/"}
        self.objects: dict[tuple[str, str], dict[str, Any]] = {}
        self.bytes: dict[tuple[str, str], bytes] = {}
        self.broken: set[str] = set()
        self.generation = 1_700_000_000_000_000
        self.seeded = False
        self._put("docs/", "")  # the marker of a folder made in the console
        self.first = self._document("docs/Holidays.txt", self.own("30 days"))
        self.second = self._document("docs/Sick leave.txt", self.own("Call before nine"))
        self._put("docs/photo.png", "an image")
        self.third = self._document("docs/travel/Hotels & flights #1.txt", self.own("Up to 150"))
        self._document("docs/travel/Trains.txt", self.own("Second class"))
        self._put("private/Diary.txt", "outside of the prefix")
        self._put("docs/Secret.txt", "in another bucket", bucket=self.other)
        self.seeded = True

    # -- data ------------------------------------------------------------------------

    def _id(self, name: str) -> str:
        return f"{self.bucket}/{hashlib.sha256(name.encode()).hexdigest()}"

    def _put(self, name: str, text: str, *, bucket: str = "", size: int | None = None) -> None:
        """Every upload makes a new generation; nothing can be changed in place."""
        content = text.encode()
        self.generation += 1
        moment = millis(self.tick() if self.seeded else self.early())
        key = (bucket or self.bucket, name)
        self.bytes[key] = content
        self.objects[key] = {
            "name": name,
            "bucket": key[0],
            "generation": str(self.generation),
            "metageneration": "1",
            "contentType": "application/octet-stream",
            "size": str(len(content) if size is None else size),
            "md5Hash": base64.b64encode(hashlib.md5(content).digest()).decode(),
            "crc32c": "AAAAAA==",
            "timeCreated": moment,
            "updated": moment,
        }

    def _document(self, name: str, text: str) -> str:
        self._put(name, text)
        self.expected[self._id(name)] = Expect(
            name.rpartition("/")[2], UNKNOWN, content=text.encode()
        )
        return name

    def _remove(self, name: str) -> str:
        del self.objects[self.bucket, name]
        del self.expected[self._id(name)]
        return self.bytes.pop((self.bucket, name)).decode()

    def add_item(self, title: str, text: str) -> str:
        return self._id(self._document(f"docs/{title}.txt", text))

    def edit(self) -> None:
        self._document(self.first, self.own("28 days from now on"))

    def rename(self) -> None:
        self._document("docs/Vacation.txt", self._remove(self.first))

    def move(self) -> None:
        """Into another folder, and another one out of the prefix."""
        self._document("docs/travel/Holidays.txt", self._remove(self.first))
        self._put("private/Sick leave.txt", self._remove(self.second))

    def delete(self) -> None:
        self._remove(self.second)

    def add_sparse(self) -> None:
        """As for an object under a customer-managed key, and even less."""
        name = self._document("docs/Sparse.txt", "almost nothing known")
        for field in ("md5Hash", "crc32c", "size", "updated", "timeCreated", "contentType"):
            del self.objects[self.bucket, name][field]

    def add_odd(self) -> None:
        self._put("docs/Huge.txt", "small in truth", size=10**12)
        self._put("docs/Empty.txt", "")
        self._put("docs/Locked.txt", "needs a key")
        self.objects[self.bucket, "docs/Locked.txt"]["customerEncryption"] = {
            "encryptionAlgorithm": "AES256",
            "keySha256": "simulated",
        }
        self._put("docs/Broken.txt", "cannot be downloaded")
        self.broken.add("docs/Broken.txt")
        self.expected[self._id("docs/Broken.txt")] = Expect("Broken.txt", UNKNOWN)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        # Google documents the status and reason. Retry-After is the header of HTTP itself;
        # an answer without it is covered by the connector's own tests.
        return _error(429, "rateLimitExceeded", **{"Retry-After": str(seconds)})

    def unauthorized(self) -> Answer:
        return _error(401, "authError")

    def _listing(
        self, call: Call, listing: str, kind: str, rows: list[dict[str, Any]], known: set[str]
    ) -> Answer:
        limit = int(call.query.get("maxResults", "1000"))
        check(0 < limit <= 1000, "maxResults is at most 1000")
        mask = call.query.get("fields", "")
        check(mask.startswith(_LIST_FIELDS) and mask.endswith(")"), "an unexpected fields mask")
        wanted = set(mask.removeprefix(_LIST_FIELDS).removesuffix(")").split(","))
        check(wanted <= known, f"unknown fields {sorted(wanted - known)}")
        shown, following = self.paging.cut(
            listing,
            rows,
            limit=limit,
            token=call.query.get("pageToken"),
            main=kind == "storage#objects",
        )
        body: dict[str, Any] = {"kind": kind}
        if shown:  # left out when there is nothing
            body["items"] = [{k: v for k, v in row.items() if k in wanted} for row in shown]
        if following:
            body["nextPageToken"] = following
        return Answer(200, json=body)

    @route(
        "GET",
        "/storage/v1/b/{bucket}/o",
        optional=("prefix", "maxResults", "pageToken", "fields"),
    )
    def _objects(self, call: Call, bucket: str) -> Answer:
        if bucket not in (self.bucket, self.other):
            return _error(404, "notFound")
        prefix = call.query.get("prefix", "")
        rows = [
            entry
            for (holder, name), entry in sorted(self.objects.items())
            if holder == bucket and name.startswith(prefix)
        ]
        return self._listing(call, f"{bucket}/{prefix}", "storage#objects", rows, _OBJECT_FIELDS)

    @route(
        "GET", "/storage/v1/b", query=("project",), optional=("maxResults", "pageToken", "fields")
    )
    def _buckets(self, call: Call) -> Answer:
        rows = [{"name": self.bucket}, {"name": self.other}]
        return self._listing(call, "buckets", "storage#buckets", rows, {"name"})

    @route("GET", "/download/storage/v1/b/{bucket}/o/{name:path}", query=("alt",))
    def _content(self, call: Call, bucket: str, name: str) -> Answer:
        check(call.query["alt"] == "media", "a download needs alt=media")
        raw = call.request.url.raw_path.decode().split("?")[0]
        check(raw.count("/") == 7, "the slashes of an object name must be encoded")
        if name in self.broken:
            return _error(403, "forbidden")
        if (bucket, name) not in self.objects:
            return _error(404, "notFound")
        return Answer(200, content=self.bytes[bucket, name])


SIMULATION = GoogleCloudStorage
