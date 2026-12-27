"""A DocuSign account with completed envelopes."""
# ruff: noqa: RUF012

from __future__ import annotations

import math
import time
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from tests.connector_simulation.oauth import SignIn
from tests.connector_simulation.service import Arrives, Expect, Service
from tests.connector_simulation.wire import Answer, Call, check, route

_SITE = "https://developers.docusign.com"
_REFERENCE = f"{_SITE}/docs/esign-rest-api/reference/envelopes"
_AUTH_HOST = "account.docusign.com"
_ENVELOPES = "/restapi/v2.1/accounts/{account}/envelopes"
_INCLUDES = {
    *("custom_fields", "documents", "attachments", "extensions", "folders", "recipients"),
    "payment_tabs",
}
_STATUSES = {
    *("any", "completed", "created", "declined", "deleted", "delivered", "processing", "sent"),
    *("signed", "timedout", "voided"),
}


def _time(moment: datetime) -> str:
    # DocuSign writes seven digits after the second.
    return moment.strftime("%Y-%m-%dT%H:%M:%S.1230000Z")


class DocuSign(Service):
    key = "docusign"
    docs = (
        f"{_REFERENCE}/envelopes/liststatuschanges/",
        f"{_REFERENCE}/enveloperecipients/list/",
        f"{_REFERENCE}/envelopedocuments/get/",
        f"{_SITE}/platform/auth/reference/user-info/",
        f"{_SITE}/platform/resource-limits/",
        "https://github.com/docusign/OpenAPI-Specifications",
    )
    sign_in = SignIn(
        docs=(
            f"{_SITE}/platform/auth/confidential-authcode-get-token/",
            f"{_SITE}/platform/auth/reference/scopes/",
        ),
        authorize_url=f"https://{_AUTH_HOST}/oauth/auth",
        token_url=f"https://{_AUTH_HOST}/oauth/token",
        scopes=("signature", "extended"),
        client_auth="basic",
        rotates=True,
        expires_in=28800,
        answer=lambda: {"scope": "signature extended"},
    )
    pages = 3
    main_route = "envelopes"
    arrives = {
        "new": Arrives.next,
        "delete": Arrives.full,
    }
    unsupported = {
        "edit": "a completed envelope cannot be changed, and only completed ones are synced",
        "rename": "the subject of a completed envelope cannot be changed",
        "move": "folders are personal and are not synced",
        "access_lost": "the recipients of a completed envelope cannot be changed",
        "empty_page": "pages are positions in the list, so an empty one is an error",
        "repeated_item": "pages are positions in the list",
    }

    def __init__(self, name: str) -> None:
        self.host = f"{name}.docusign.net"
        self.api_hosts = frozenset({_AUTH_HOST, self.host})
        self.account = self._guid(name, "account")
        super().__init__(name)

    # -- data ------------------------------------------------------------------------

    @staticmethod
    def _guid(name: str, thing: object) -> str:
        return str(uuid5(NAMESPACE_URL, f"{name}/{thing}"))

    def seed(self) -> None:
        self.envelopes: dict[str, dict[str, Any]] = {}
        self.recipients: dict[str, dict[str, Any]] = {}
        self.files: dict[tuple[str, str], bytes] = {}
        self.broken: set[str] = set()
        self.first = self._envelope(self.own("Lease"), self.own("Rent is due monthly"))
        self.second = self._envelope(
            self.own("Supply contract"), self.own("Ten tons"), sender="ben"
        )
        self._envelope(self.own("Partner terms"), self.own("Hidden parts"), visibility="true")
        self.open = self._envelope("Still open", "not signed yet", status="sent")

    def _user(self, name: str) -> dict[str, Any]:
        return {
            "userName": name.title(),
            "userId": self._guid(self.name, name),
            "accountId": self.account,
            "email": self.person(name),
        }

    def _recipient(self, name: str, **more: Any) -> dict[str, Any]:
        return {
            "name": name.title(),
            "email": self.person(name),
            "userId": self._guid(self.name, name),
            "recipientId": "1",
            "routingOrder": "1",
            "status": "completed",
            "deliveryMethod": "email",
            **more,
        }

    def _envelope(
        self,
        subject: str,
        text: str,
        *,
        status: str = "completed",
        sender: str = "olga",
        visibility: str = "false",
    ) -> str:
        number = len(self.envelopes) + 1
        envelope_id = self._guid(self.name, f"envelope-{number}")
        moment = self.tick() if hasattr(self, "second") and number > 4 else self.early()
        self.envelopes[envelope_id] = {
            "envelopeId": envelope_id,
            "status": status,
            "emailSubject": subject,
            "sentDateTime": _time(moment),
            "statusChangedDateTime": _time(moment),
            "completedDateTime": _time(moment) if status == "completed" else None,
            "sender": self._user(sender),
            "enforceSignerVisibility": visibility,
            "purgeState": "unpurged",
            "_folder": "sentitems",
            "_when": moment,
        }
        self.recipients[envelope_id] = {
            "signers": [
                self._recipient("sina"),
                self._recipient("emma", clientUserId="1001"),
                self._recipient("carl", requireIdLookup="true", accessCode="placeholder"),
            ],
            "carbonCopies": [self._recipient("cora", routingOrder="2")],
            "agents": [],
            "recipientCount": "4",
            "currentRoutingOrder": "2",
        }
        self.files[envelope_id, "1"] = f"%PDF-1.7\n{text}\n%%EOF".encode()
        if status == "completed":
            readers = {self.person("olga"), self.person(sender)}
            if sender == "olga" and visibility == "false":
                readers |= {self.person("sina"), self.person("cora")}
            self._expect(envelope_id, subject, frozenset(readers))
        return envelope_id

    def _expect(self, envelope_id: str, subject: str, readers: frozenset[str]) -> None:
        self.expected[f"envelope:{envelope_id}"] = Expect(
            subject, readers, ("Status: Completed", "Sina (signer)", "Cora (copy)")
        )
        self.expected[f"document:{envelope_id}:1"] = Expect(
            f"{subject}.docx", readers, content=self.files[envelope_id, "1"]
        )

    def add_item(self, title: str, text: str) -> str:
        return f"document:{self._envelope(title, text)}:1"

    def new(self) -> None:
        """One is sent and completed. Another one was open, is corrected, and is completed."""
        super().new()
        now, subject = self.tick(), self.own("Corrected offer")
        self.envelopes[self.open].update(
            status="completed",
            emailSubject=subject,
            statusChangedDateTime=_time(now),
            completedDateTime=_time(now),
            _when=now,
        )
        self.files[self.open, "1"] = f"%PDF-1.7\n{self.own('New price')}\n%%EOF".encode()
        people = ("olga", "sina", "cora")
        self._expect(self.open, subject, frozenset(self.person(name) for name in people))

    def delete(self) -> None:
        """Out of the recycle bin: no search finds it, though its id still opens it."""
        self.envelopes[self.first]["_folder"] = None
        del self.expected[f"envelope:{self.first}"], self.expected[f"document:{self.first}:1"]

    def add_sparse(self) -> None:
        envelope_id = self._envelope("", self.own("no subject"))
        envelope = self.envelopes[envelope_id]
        for name in ("emailSubject", "sentDateTime", "enforceSignerVisibility", "purgeState"):
            envelope[name] = None
        envelope["sender"] = None
        self.recipients[envelope_id] = {"signers": []}
        readers = frozenset({self.person("olga")})
        self.expected[f"envelope:{envelope_id}"] = Expect(
            f"Envelope {envelope_id[:8]}", readers, ("Status: Completed",)
        )
        self.expected[f"document:{envelope_id}:1"] = Expect(
            "Document 1", readers, content=self.files[envelope_id, "1"]
        )

    def add_odd(self) -> None:
        purged = self._envelope(self.own("Purged"), "gone")
        self.envelopes[purged]["purgeState"] = "documents_purged"
        del self.expected[f"document:{purged}:1"]
        broken = self._envelope(self.own("Broken"), "cannot be downloaded")
        self.broken.add(broken)
        want = self.expected[f"document:{broken}:1"]
        self.expected[f"document:{broken}:1"] = Expect(want.title, want.readers)
        trashed = self._envelope(self.own("In the bin"), "deleted")
        self.envelopes[trashed]["_folder"] = "recyclebin"
        del self.expected[f"envelope:{trashed}"], self.expected[f"document:{trashed}:1"]

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return Answer(
            429,
            headers={
                "X-RateLimit-Limit": "3000",
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(math.ceil(time.time()) + seconds),
            },
            json={
                "errorCode": "HOURLY_APIINVOCATION_LIMIT_EXCEEDED",
                "message": "The maximum number of hourly API invocations has been exceeded.",
            },
        )

    def unauthorized(self) -> Answer:
        body = {"errorCode": "AUTHORIZATION_INVALID_TOKEN", "message": "simulated"}
        return Answer(401, json=body)

    @staticmethod
    def _ok(body: dict[str, Any]) -> Answer:
        usage = {"X-RateLimit-Limit": "3000", "X-RateLimit-Remaining": "2900"}
        return Answer(200, headers=usage, json=body)

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"errorCode": "ENVELOPE_DOES_NOT_EXIST", "message": "simulated"})

    def _shown(self, envelope: dict[str, Any], include: str) -> dict[str, Any]:
        wanted = set(include.split(",")) if include else set()
        check(wanted <= _INCLUDES, f"unknown parts {sorted(wanted - _INCLUDES)}")
        shown = {k: v for k, v in envelope.items() if v is not None and k[0] != "_"}
        if "documents" in wanted:
            subject = envelope["emailSubject"]
            first: dict[str, Any] = {"documentId": "1", "type": "content", "order": "1"}
            if subject is not None:
                first["name"] = f"{subject}.docx"
            certificate = {"documentId": "certificate", "name": "Summary", "type": "summary"}
            shown["envelopeDocuments"] = [first, certificate]
        if "folders" in wanted:
            folder = envelope["_folder"]
            shown["folders"] = [{"type": folder, "folderId": "f1"}] if folder else []
        return shown

    @route("GET", "/oauth/userinfo", host=_AUTH_HOST)
    def _userinfo(self, call: Call) -> Answer:
        account = {
            "account_id": self.account,
            "is_default": True,
            "account_name": self.name,
            "base_uri": f"https://{self.host}",
        }
        other = {**account, "account_id": self._guid(self.name, "other"), "is_default": False}
        olga = self._user("olga")
        person = {"sub": olga["userId"], "name": olga["userName"], "email": olga["email"]}
        return Answer(200, json={**person, "accounts": [other, account]})

    @route(
        "GET",
        _ENVELOPES,
        optional=(
            *("from_date", "envelope_ids"),
            *("to_date", "from_to_status", "status", "include", "count", "start_position"),
            *("order_by", "order"),
        ),
    )
    def _envelopes(self, call: Call, account: str) -> Answer:
        check(account == self.account, "another account")
        query = call.query
        check({"from_date", "envelope_ids"} & set(query), "needs from_date or envelope_ids")
        if "envelope_ids" in query:
            return self._by_id(query)
        count, start = int(query.get("count", "100")), int(query.get("start_position", "0"))
        check(1 <= count <= 1000, "count is at most 1000")
        statuses = set(query.get("status", "any").split(","))
        check(statuses <= _STATUSES, "an unknown status")
        qualifier = query.get("from_to_status", "Changed")
        check(qualifier in {"Changed", "Completed"}, "an unknown status qualifier")
        check(query.get("order", "asc") in {"asc", "desc"}, "an unknown order")
        check(query.get("order_by") in {"completed", "status_changed"}, "an unknown order_by")
        after = datetime.fromisoformat(query["from_date"])
        # The end of the span is now, by the clock of the service.
        before = max(datetime.now(UTC), self.now)
        if "to_date" in query:
            before = datetime.fromisoformat(query["to_date"])
        check(after.tzinfo and before.tzinfo, "a time without a zone")
        rows = [
            self._shown(envelope, query.get("include", ""))
            for envelope in self.envelopes.values()
            if envelope["status"] in statuses
            and envelope["_folder"]
            and after <= envelope["_when"] <= before
        ]
        rows.sort(key=lambda row: str(row["statusChangedDateTime"]))
        listing = f"{qualifier}-{query['from_date']}"
        shown, more = self.paging.numbered(listing, rows, limit=count, start=start, main=True)
        body: dict[str, Any] = {
            "resultSetSize": str(len(shown)),
            "startPosition": str(start),
            "totalSetSize": str(len(rows)),
            "nextUri": None,
        }
        if shown:
            body.update(envelopes=shown, endPosition=str(start + len(shown) - 1))
        if more:
            position = start + len(shown)
            self.paging.handed[f"offset:{listing}:{position}"] = (listing, position)
            body["nextUri"] = f"/accounts/{account}/envelopes?start_position={position}"
        return self._ok(body)

    def _by_id(self, query: dict[str, str]) -> Answer:
        check(set(query) <= {"envelope_ids", "include", "count"}, "mixed search terms")
        rows = [
            self._shown(self.envelopes[i], query.get("include", ""))
            for i in query["envelope_ids"].split(",")
            if i in self.envelopes and self.envelopes[i]["_folder"]
        ]
        body = {"resultSetSize": str(len(rows)), "totalSetSize": str(len(rows))}
        return self._ok({**body, "envelopes": rows} if rows else body)

    @route("GET", f"{_ENVELOPES}/{{envelope}}", optional=("include",))
    def _one_envelope(self, call: Call, account: str, envelope: str) -> Answer:
        if envelope not in self.envelopes:
            return self._missing()
        return self._ok(self._shown(self.envelopes[envelope], call.query.get("include", "")))

    @route("GET", f"{_ENVELOPES}/{{envelope}}/recipients")
    def _recipients_of(self, call: Call, account: str, envelope: str) -> Answer:
        if envelope not in self.recipients:
            return self._missing()
        return self._ok(self.recipients[envelope])

    @route("GET", f"{_ENVELOPES}/{{envelope}}/documents/{{document}}")
    def _document(self, call: Call, account: str, envelope: str, document: str) -> Answer:
        check(document.isdecimal(), "only single documents are asked for")
        if envelope in self.broken or (envelope, document) not in self.files:
            return self._missing()
        return Answer(
            200,
            content=self.files[envelope, document],
            headers={
                "Content-Type": "application/pdf",
                "Content-Disposition": f'file; filename="d.pdf"; documentid="{document}"',
            },
        )


SIMULATION = DocuSign
