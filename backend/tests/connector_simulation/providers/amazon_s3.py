"""One Amazon S3 bucket, read with an access key instead of a sign-in in the browser.

Signatures are checked with the signer of the AWS SDK, not with the one of the connector.
"""
# ruff: noqa: RUF012

from __future__ import annotations

import base64
import hashlib
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote_plus
from xml.sax.saxutils import escape

from botocore.auth import S3SigV4Auth  # type: ignore[import-untyped]
from botocore.awsrequest import AWSRequest  # type: ignore[import-untyped]
from botocore.credentials import Credentials  # type: ignore[import-untyped]

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_API = "https://docs.aws.amazon.com/AmazonS3/latest/API"
_SIGV4 = (
    "https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_sigv-create-signed-request.html"
)
_REGION = "eu-central-1"
_FOLDER = "handbook/"
_NO_TIME = "S3 answers 503 Slow Down without a time, so the connector always waits a minute"


class AccessKey(SignInServer):
    """The key pair of an IAM user: no browser, no refresh, nothing to give back."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.renew()

    def renew(self) -> None:
        """The administrator makes another key."""
        self.generation += 1
        # Placeholders in the form of a key, made here and good nowhere else.
        self.key_id = f"SIMULATED{self.tag.upper()}{self.generation:08d}"
        self.access = f"simulated-placeholder-{self.tag}-{self.generation}-end"
        self.active = True

    def end_access(self) -> None:
        self.active = False

    def secrets(self) -> list[str]:
        return [
            f"simulated-placeholder-{self.tag}-{number}-end"
            for number in range(1, self.generation + 1)
        ]


class AmazonS3(Service):
    key = "amazon_s3"
    docs = (
        f"{_API}/API_ListObjectsV2.html",
        f"{_API}/API_GetObject.html",
        f"{_API}/API_Object.html",
        f"{_API}/API_Error.html",
        "https://docs.aws.amazon.com/general/latest/gr/s3.html",
        "https://docs.aws.amazon.com/AmazonS3/latest/userguide/VirtualHosting.html",
    )
    settings = {"prefix": "handbook"}
    pages = 3
    main_route = "list"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        # A renamed or moved object is a new one and a deleted one; a listing does not show
        # what is gone, so the run after the next, a full pass, removes the old one.
        "rename": Arrives.second,
        "move": Arrives.second,
        "delete": Arrives.second,
    }
    unsupported = {
        "access_lost": "S3 does not say which people may read a file; every item stays closed",
        "refresh": "an access key does not expire and has no refresh",
        "short_limit": _NO_TIME,
        "rate_limit": _NO_TIME,
    }

    def __init__(self, name: str) -> None:
        self.bucket = f"simulated-{name}"
        # Every bucket has a host of its own.
        self.api_hosts = frozenset({f"{self.bucket}.s3.{_REGION}.amazonaws.com"})
        self.sign_in = SignIn(
            docs=(_SIGV4,), authorize_url="", token_url="", scopes=(), refresh_extra=None
        )
        super().__init__(name)
        self.auth: AccessKey = AccessKey(name, self.sign_in)
        # What the credential holds after connecting.
        self.sign_in.keeps["service_account_json"] = self.account()  # type: ignore[assignment]

    def account(self) -> dict[str, str]:
        """What the administrator types in."""
        return {
            "access_key_id": self.auth.key_id,
            "secret_access_key": self.auth.access,
            "region": _REGION,
            "bucket": self.bucket,
        }

    # -- the signature -----------------------------------------------------------------

    def knows(self, call: Call) -> bool:
        return call.host in self.api_hosts

    def is_signed_in(self, call: Call) -> bool:
        if call.host not in self.api_hosts:
            return False
        auth = self.auth
        return auth.active and call.headers.get("authorization") == self._signature(call)

    def _signature(self, call: Call) -> str:
        moment = call.headers.get("x-amz-date", "")
        signed = AWSRequest(
            method=call.method,
            # As sent, before anything on the way could decode it.
            url=f"https://{call.host}{call.request.url.raw_path.decode()}",
            headers={
                "Host": call.headers["host"],
                "X-Amz-Date": moment,
                "X-Amz-Content-SHA256": call.headers.get("x-amz-content-sha256", ""),
            },
        )
        signed.context["timestamp"] = moment
        signer = S3SigV4Auth(Credentials(self.auth.key_id, self.auth.access), "s3", _REGION)
        text = signer.string_to_sign(signed, signer.canonical_request(signed))
        signer._inject_signature_to_request(signed, signer.signature(text, signed))
        return str(signed.headers["Authorization"])

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        sent = datetime.strptime(call.headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        check(abs((datetime.now(UTC) - sent).total_seconds()) < 900, "the time is wrong")
        empty = hashlib.sha256(b"").hexdigest()
        check(call.headers["x-amz-content-sha256"] == empty, "the hash of the body is wrong")
        everything = call.everything()
        check(not any(s in everything for s in self.secrets()), "the secret key was sent")

    def unauthorized(self) -> Answer:
        return self._error(403, "InvalidAccessKeyId")

    def rate_limited(self, seconds: int) -> Answer:
        return self._error(503, "SlowDown")

    @staticmethod
    def _error(status: int, code: str) -> Answer:
        body = f"<Error><Code>{code}</Code><Message>simulated</Message></Error>"
        return Answer(status, content=f'<?xml version="1.0" encoding="UTF-8"?>\n{body}'.encode())

    # -- the bucket ----------------------------------------------------------------------

    def seed(self) -> None:
        self.objects: dict[str, dict[str, Any]] = {}
        self.unreadable: set[str] = set()
        self._put(_FOLDER, b"")
        self.first = self._put(f"{_FOLDER}Holidays.txt", self.own("30 days").encode())
        self._put(f"{_FOLDER}Photo.png", b"an image")
        self.second = self._put(f"{_FOLDER}Sick leave.txt", self.own("Call before nine").encode())
        self._put(f"{_FOLDER}travel/Flights.txt", self.own("Economy").encode())
        self._put(f"{_FOLDER}travel/Hotels.txt", self.own("Up to 150").encode())
        self._put("handbook-private/Secret.txt", b"not chosen")

    @staticmethod
    def _id(key: str) -> str:
        return base64.urlsafe_b64encode(key.encode()).decode().rstrip("=")

    def _put(self, key: str, content: bytes, *, expected: bool = True, **fields: Any) -> str:
        self.objects[key] = {
            "content": content,
            "LastModified": millis(self.tick() if hasattr(self, "second") else self.early()),
            "ETag": f'"{hashlib.md5(content, usedforsecurity=False).hexdigest()}"',
            "Size": len(content),
            "StorageClass": "STANDARD",
            **fields,
        }
        if expected and key.startswith(_FOLDER) and key.endswith(".txt"):
            title = key.rpartition("/")[2]
            self.expected[self._id(key)] = Expect(title, UNKNOWN, content=content)
        return key

    def _remove(self, key: str) -> bytes:
        self.expected.pop(self._id(key), None)
        content: bytes = self.objects.pop(key)["content"]
        return content

    def add_item(self, title: str, text: str) -> str:
        return self._id(self._put(f"{_FOLDER}{title}.txt", text.encode()))

    def edit(self) -> None:
        self._put(self.first, self.own("28 days from now on").encode())

    def rename(self) -> None:
        self.first = self._put(f"{_FOLDER}Vacation.txt", self._remove(self.first))

    def move(self) -> None:
        """Into another folder, and another one out of the chosen folder."""
        self.first = self._put(f"{_FOLDER}travel/Holidays.txt", self._remove(self.first))
        self._put("handbook-private/Sick leave.txt", self._remove(self.second))

    def delete(self) -> None:
        self._remove(self.second)

    def add_sparse(self) -> None:
        nothing = dict.fromkeys(("ETag", "LastModified", "StorageClass"))
        self._put(f"{_FOLDER}Sparse.txt", b"almost nothing known", **nothing)

    def add_odd(self) -> None:
        self._put(f"{_FOLDER}Huge.txt", b"small in truth", expected=False, Size=10**12)
        self._put(f"{_FOLDER}Empty.txt", b"", expected=False)
        self._put(f"{_FOLDER}Cold.txt", b"archived", expected=False, StorageClass="GLACIER")
        self._put(f"{_FOLDER}../Up.txt", b"rewritten on the way", expected=False)
        self._put(f"{_FOLDER}.txt", b"no name", expected=False)
        broken = self._put(
            f"{_FOLDER}Broken.txt", b"in an archive tier", StorageClass="INTELLIGENT_TIERING"
        )
        self.unreadable.add(broken)
        self.expected[self._id(broken)] = Expect("Broken.txt", UNKNOWN)

    # -- API -----------------------------------------------------------------------------

    @route(
        "GET",
        "/",
        query=("list-type",),
        optional=("encoding-type", "max-keys", "prefix", "continuation-token"),
    )
    def _list(self, call: Call) -> Answer:
        query = call.query
        check(query["list-type"] == "2", "list-type must be 2")
        check(query.get("encoding-type", "url") == "url", "url is the only encoding")
        limit = int(query.get("max-keys", "1000"))
        check(0 < limit <= 1000, "max-keys is at most 1000")
        prefix = query.get("prefix", "")
        keys = sorted((k for k in self.objects if k.startswith(prefix)), key=str.encode)
        shown, following = self.paging.cut(
            f"list-{prefix}", keys, limit=limit, token=query.get("continuation-token"), main=True
        )

        def name(value: str) -> str:
            return quote_plus(value, safe="/") if "encoding-type" in query else escape(value)

        parts = [
            f"<Name>{self.bucket}</Name>",
            f"<Prefix>{name(prefix)}</Prefix>",
            f"<KeyCount>{len(shown)}</KeyCount><MaxKeys>{limit}</MaxKeys>",
            "<EncodingType>url</EncodingType>" if "encoding-type" in query else "",
            f"<IsTruncated>{'true' if following else 'false'}</IsTruncated>",
            f"<NextContinuationToken>{following}</NextContinuationToken>" if following else "",
        ]
        for key in shown:
            fields = "".join(
                f"<{field}>{escape(str(value))}</{field}>"
                for field, value in self.objects[key].items()
                if field != "content" and value is not None
            )
            parts.append(f"<Contents><Key>{name(key)}</Key>{fields}</Contents>")
        body = "".join(parts)
        return Answer(
            200,
            headers={"content-type": "application/xml"},
            content=(
                '<?xml version="1.0" encoding="UTF-8"?>\n<ListBucketResult '
                f'xmlns="http://s3.amazonaws.com/doc/2006-03-01/">{body}</ListBucketResult>'
            ).encode(),
        )

    @route("GET", "/{key:path}")
    def _object(self, call: Call, key: str) -> Answer:
        if key not in self.objects:
            return self._error(404, "NoSuchKey")
        if key in self.unreadable:
            return self._error(403, "InvalidObjectState")
        return Answer(200, content=self.objects[key]["content"])


SIMULATION = AmazonS3
