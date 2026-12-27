"""One Azure storage account with two chosen containers and another one, read with an account SAS.

The signature is computed as Microsoft documents it, so a changed or lost value is refused.
"""
# ruff: noqa: RUF012

from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any
from urllib.parse import urlencode
from xml.sax.saxutils import escape

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_API = "https://learn.microsoft.com/en-us/rest/api/storageservices"
_SUFFIX = "blob.core.windows.net"
_FOLDER = "handbook/"
# Values of an account SAS in the order of its string-to-sign (create-account-sas).
_SIGNED = ("sp", "ss", "srt", "st", "se", "sip", "spr", "sv", "ses")
_SAS = (*_SIGNED, "sig", "api-version")
_NO_TIME = "Azure answers 503 Server Busy without a time, so the connector always waits 30 seconds"


class SharedAccess(SignInServer):
    """An account SAS that the administrator makes in the portal: no browser and no refresh."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.issued: list[str] = []
        self.renew()

    def renew(self) -> None:
        """Another account key, and a SAS made with it."""
        self.generation += 1
        self.values = {
            "sv": "2022-11-02",
            "ss": "b",
            "srt": "sco",
            "sp": "rl",
            "se": iso(datetime.now(UTC) + timedelta(days=90)),
            "st": iso(datetime.now(UTC) - timedelta(days=1)),
            "spr": "https",
        }
        self.access = self.sign(self.values, self.generation)
        self.issued.append(self.access)
        self.active = True

    def end_access(self) -> None:
        self.active = False

    def sign(self, values: dict[str, str], generation: int) -> str:
        # A placeholder made here and good nowhere else.
        key = f"simulated-placeholder-{self.tag}-{generation}".encode()
        text = "".join(f"{values.get(name, '')}\n" for name in _SIGNED)
        signed = hmac.new(key, f"simulated{self.tag}\n{text}".encode(), hashlib.sha256)
        return base64.b64encode(signed.digest()).decode()

    def secrets(self) -> list[str]:
        # Azure takes a SAS in the address and nowhere else. There it is percent-encoded, and the
        # "=" at its end keeps this form out; ``check_call`` looks at every other place.
        return list(self.issued)


class AzureBlobStorage(Service):
    key = "azure_blob_storage"
    docs = (
        f"{_API}/list-blobs",
        f"{_API}/list-containers2",
        f"{_API}/get-blob",
        f"{_API}/status-and-error-codes2",
        f"{_API}/common-rest-api-error-codes",
        f"{_API}/blob-service-error-codes",
        f"{_API}/versioning-for-the-azure-storage-services",
        f"{_API}/naming-and-referencing-containers--blobs--and-metadata",
    )
    pages = 4
    main_route = "blobs"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        # A renamed or moved blob is a new one and a deleted one; a listing does not show what
        # is gone, so the run after the next, a full pass, removes the old one.
        "rename": Arrives.second,
        "move": Arrives.second,
        "delete": Arrives.second,
    }
    unsupported = {
        "access_lost": "a SAS does not say which people may read a file; every item stays closed",
        "refresh": "a SAS has a fixed end and no refresh",
        "short_limit": _NO_TIME,
        "rate_limit": _NO_TIME,
    }

    def __init__(self, name: str) -> None:
        self.api_hosts = frozenset({f"simulated{name}.{_SUFFIX}"})
        self.sign_in = SignIn(
            docs=(f"{_API}/create-account-sas",),
            authorize_url="",
            token_url="",
            scopes=(),
            refresh_extra=None,
        )
        super().__init__(name)
        self.auth: SharedAccess = SharedAccess(name, self.sign_in)
        # What the credential holds after connecting.
        self.sign_in.keeps["service_account_json"] = self.key_fields()  # type: ignore[assignment]

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        (host,) = self.api_hosts
        query = urlencode({**self.auth.values, "sig": wrong or self.auth.access})
        return {"sas_url": f"https://{host}/?{query}"}

    # -- the SAS -------------------------------------------------------------------------

    def knows(self, call: Call) -> bool:
        return call.host in self.api_hosts

    def is_signed_in(self, call: Call) -> bool:
        if call.host not in self.api_hosts or not self.auth.active:
            return False
        given = {name: call.query[name] for name in _SIGNED if name in call.query}
        return call.query.get("sig") == self.auth.sign(given, self.auth.generation)

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        check(call.query.get("api-version", "") >= "2021-02-12", "an old version of the API")
        check(call.headers.get("x-ms-version") == call.query["api-version"], "two versions")
        check("authorization" not in call.headers, "a SAS and another sign-in")
        headers = str(call.headers)
        check(not any(secret in headers for secret in self.secrets()), "the SAS is in a header")

    def unauthorized(self) -> Answer:
        return self._error(403, "AuthenticationFailed")

    def rate_limited(self, seconds: int) -> Answer:
        return self._error(503, "ServerBusy")

    @staticmethod
    def _error(status: int, code: str) -> Answer:
        body = f"<Error><Code>{code}</Code><Message>simulated</Message></Error>"
        return Answer(
            status,
            headers={"x-ms-error-code": code, "content-type": "application/xml"},
            content=f'\ufeff<?xml version="1.0" encoding="utf-8"?>{body}'.encode(),
        )

    # -- the account -----------------------------------------------------------------------

    def seed(self) -> None:
        self.docs_box, self.team_box = f"docs-{self.name}", f"team-{self.name}"
        self.other_box = f"zz-other-{self.name}"
        self.settings = {"containers": [self.docs_box, self.team_box], "prefix": "handbook"}
        self.blobs: dict[tuple[str, str], dict[str, Any]] = {}
        self.unreadable: set[str] = set()
        self.changes = 0x8DC000000000000
        self.seeded = False
        # An account with a hierarchical namespace lists its folders, too.
        self._put("handbook", b"", ResourceType="directory")
        self._put("handbook/travel", b"", ResourceType="directory")
        self.first = self._put(f"{_FOLDER}Holidays.txt", self.own("30 days").encode())
        self._put(f"{_FOLDER}Photo.png", b"an image")
        self.second = self._put(f"{_FOLDER}Sick leave.txt", self.own("Call before nine").encode())
        self._put(f"{_FOLDER}travel/Hotels & flights #1.txt", self.own("Up to 150").encode())
        self._put(f"{_FOLDER}Holidays.txt", self.own("Team days").encode(), box=self.team_box)
        self._put(f"{_FOLDER}Rules.txt", self.own("Be kind").encode(), box=self.team_box)
        self._put("handbook-private/Secret.txt", b"outside of the folder")
        self._put(f"{_FOLDER}Hidden.txt", b"in another container", box=self.other_box)
        self.seeded = True

    @staticmethod
    def _id(box: str, name: str) -> str:
        return f"{box}/{hashlib.sha256(name.encode()).hexdigest()}"

    def _put(
        self, name: str, content: bytes, *, box: str = "", expected: bool = True, **fields: Any
    ) -> str:
        box = box or self.docs_box
        self.changes += 1
        moment = self.tick() if self.seeded else self.early()
        self.blobs[box, name] = {
            "content": content,
            "Creation-Time": format_datetime(moment, usegmt=True),
            "Last-Modified": format_datetime(moment, usegmt=True),
            "Etag": f"0x{self.changes:X}",
            "ResourceType": "file",
            "Content-Length": len(content),
            "Content-Type": "application/octet-stream",
            "BlobType": "BlockBlob",
            "AccessTier": "Hot",
            **fields,
        }
        chosen = box != self.other_box and name.startswith(_FOLDER) and name.endswith(".txt")
        if expected and chosen:
            title = name.rpartition("/")[2]
            self.expected[self._id(box, name)] = Expect(title, UNKNOWN, content=content)
        return name

    def _remove(self, name: str) -> bytes:
        self.expected.pop(self._id(self.docs_box, name), None)
        content: bytes = self.blobs.pop((self.docs_box, name))["content"]
        return content

    def add_item(self, title: str, text: str) -> str:
        return self._id(self.docs_box, self._put(f"{_FOLDER}{title}.txt", text.encode()))

    def edit(self) -> None:
        self._put(self.first, self.own("28 days from now on").encode())

    def rename(self) -> None:
        self.first = self._put(f"{_FOLDER}Vacation.txt", self._remove(self.first))

    def move(self) -> None:
        """Into the other chosen container, and another one out of the chosen folder."""
        self._put(f"{_FOLDER}Moved.txt", self._remove(self.first), box=self.team_box)
        self._put("handbook-private/Sick leave.txt", self._remove(self.second))

    def delete(self) -> None:
        self._remove(self.second)

    def add_sparse(self) -> None:
        nothing = dict.fromkeys(set(self.blobs[self.docs_box, self.first]) - {"content"})
        self._put(f"{_FOLDER}Sparse.txt", b"almost nothing known", **nothing)

    def add_odd(self) -> None:
        self._put(f"{_FOLDER}Huge.txt", b"small", expected=False, **{"Content-Length": 10**12})
        self._put(f"{_FOLDER}Empty.txt", b"", expected=False)
        self._put(f"{_FOLDER}Cold.txt", b"archived", expected=False, AccessTier="Archive")
        locked = {"CustomerProvidedKeySha256": "simulated"}
        self._put(f"{_FOLDER}Locked.txt", b"needs a key", expected=False, **locked)
        self._put(f"{_FOLDER}Folder.txt", b"", expected=False, ResourceType="directory")
        self._put(f"{_FOLDER}../Up.txt", b"rewritten on the way", expected=False)
        self._put(f"{_FOLDER}.txt", b"no name", expected=False)
        # Moved to the archive between the listing and the download.
        self.unreadable.add(self._put(f"{_FOLDER}Broken.txt", b"archived now"))
        broken = self._id(self.docs_box, f"{_FOLDER}Broken.txt")
        self.expected[broken] = Expect("Broken.txt", UNKNOWN)

    # -- API -----------------------------------------------------------------------------

    def _listing(
        self, call: Call, listing: str, rows: list[Any], *, main: bool
    ) -> tuple[list[Any], str]:
        """The rows of a page, and the elements that repeat the request."""
        check(call.query["comp"] == "list", "comp must be list")
        limit = int(call.query.get("maxresults", "5000"))
        check(0 < limit <= 5000, "maxresults is 1 to 5000")
        shown, self.following = self.paging.cut(
            listing, rows, limit=limit, token=call.query.get("marker"), main=main
        )
        # Only what was asked for is repeated.
        elements = {"Prefix": "prefix", "Marker": "marker", "MaxResults": "maxresults"}
        return shown, "".join(
            f"<{element}>{escape(call.query[name])}</{element}>"
            for element, name in elements.items()
            if name in call.query
        )

    def _page(self, call: Call, attributes: str, body: str) -> Answer:
        marker = (
            f"<NextMarker>{self.following}</NextMarker>" if self.following else "<NextMarker />"
        )
        return Answer(
            200,
            headers={"content-type": "application/xml"},
            content=(
                '\ufeff<?xml version="1.0" encoding="utf-8"?>'
                f'<EnumerationResults ServiceEndpoint="https://{call.host}/"{attributes}>'
                f"{body}{marker}</EnumerationResults>"
            ).encode(),
        )

    @route("GET", "/", query=("comp",), optional=("prefix", "marker", "maxresults", *_SAS))
    def _containers(self, call: Call) -> Answer:
        boxes = [
            box
            for box in (self.docs_box, self.team_box, self.other_box)
            if box.startswith(call.query.get("prefix", ""))
        ]
        shown, repeated = self._listing(call, "containers", boxes, main=False)
        rows = "".join(f"<Container><Name>{box}</Name></Container>" for box in shown)
        return self._page(call, "", f"{repeated}<Containers>{rows}</Containers>")

    @route(
        "GET",
        "/{box}",
        query=("restype", "comp"),
        optional=("prefix", "marker", "maxresults", *_SAS),
    )
    def _blobs(self, call: Call, box: str) -> Answer:
        check(call.query["restype"] == "container", "restype must be container")
        if box not in (self.docs_box, self.team_box, self.other_box):
            return self._error(404, "ContainerNotFound")
        prefix = call.query.get("prefix", "")
        names = sorted(name for holder, name in self.blobs if holder == box)
        names = [name for name in names if name.startswith(prefix)]
        shown, repeated = self._listing(call, f"{box}-{prefix}", names, main=True)
        rows = []
        for name in shown:
            fields = "".join(
                f"<{field}>{escape(str(value))}</{field}>"
                for field, value in self.blobs[box, name].items()
                if field != "content" and value is not None
            )
            name = escape(name)
            rows.append(f"<Blob><Name>{name}</Name><Properties>{fields}</Properties></Blob>")
        blobs = f"<Blobs>{''.join(rows)}</Blobs>" if rows else "<Blobs />"
        return self._page(call, f' ContainerName="{box}"', f"{repeated}{blobs}")

    @route("GET", "/{box}/{name:path}", optional=_SAS)
    def _content(self, call: Call, box: str, name: str) -> Answer:
        if (box, name) not in self.blobs:
            return self._error(404, "BlobNotFound")
        if name in self.unreadable:
            return self._error(409, "BlobArchived")
        return Answer(200, content=self.blobs[box, name]["content"])


SIMULATION = AzureBlobStorage
