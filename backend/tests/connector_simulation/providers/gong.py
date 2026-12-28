"""A Gong company with one workspace that is synced and one that is not."""
# ruff: noqa: RUF012

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from tests.connector_simulation.oauth import SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_API = "https://help.gong.io/apidocs"
_HOST = "us-12345.api.gong.io"
_SALES, _OTHER = "623457276584334", "623457276584335"
_SCOPES = (
    "api:calls:read:extensive",
    "api:calls:read:transcript",
    "api:permission-profile:read",
    "api:users:read",
    "api:workspaces:read",
)
# People of the company: olga owns the calls, mara is her manager, adam's profile opens all
# calls, nils is in another team, and lea has left.
_OLGA, _MARA, _ADAM, _NILS, _LEA = (f"23459948484842{n}" for n in range(1, 6))
_NOT_FOUND = "No calls found corresponding to the provided filters"


class Gong(Service):
    key = "gong"
    docs = (
        f"{_API}/introduction",
        f"{_API}/retrieve-detailed-call-data-by-various-filters",
        f"{_API}/retrieve-transcripts-of-calls",
        f"{_API}/list-all-users",
        f"{_API}/list-all-company-workspaces",
        f"{_API}/list-permission-profiles-for-a-specified-workspace",
        f"{_API}/list-users-with-a-specified-permission-profile",
    )
    sign_in = SignIn(
        docs=("https://help.gong.io/docs/create-an-app-for-gong",),
        authorize_url="https://app.gong.io/oauth2/authorize",
        token_url="https://app.gong.io/oauth2/generate-customer-token",
        scopes=_SCOPES,
        client_auth="basic",
        rotates=True,
        expires_in=86_400,
        answer=lambda: {
            "scope": " ".join(_SCOPES),
            "api_base_url_for_customer": f"https://{_HOST}",
        },
        keeps={"api_base_url": f"https://{_HOST}"},
    )
    api_hosts = frozenset({_HOST})
    settings = {"workspaces": [_SALES]}
    pages = 5
    main_route = "calls_extensive"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {"move": "a Gong call is in no folder; it stays in its workspace"}
    narrows = True

    def seed(self) -> None:
        # The size of a page cannot be asked for; "up to 100" may be fewer.
        self.paging.cap = 2
        self.users = {
            user: {
                "id": user,
                "emailAddress": self.person(name),
                "firstName": name.title(),
                "active": name != "lea",
                "managerId": _MARA if name == "olga" else None,
            }
            for user, name in (
                *((_OLGA, "olga"), (_MARA, "mara"), (_ADAM, "adam")),
                *((_NILS, "nils"), (_LEA, "lea")),
            )
        }
        self.profiles: dict[str, dict[str, Any]] = {}
        self.members: dict[str, list[str]] = {}
        self._profile("1", "all", _ADAM, _LEA)
        self._profile("2", "report-to-them", _MARA)
        self._profile("3", "own", _OLGA, _NILS)
        self.calls: dict[str, dict[str, Any]] = {}
        self.words: dict[str, str] = {}
        self.unfinished: set[str] = set()
        self.first = self._call("Discovery", "We need this in May", age=1)
        self.second = self._call("Demo", "The demo went well", age=2)
        self.private = self._call("Salary talk", "between us", age=3, private=True)
        self._call("Kickoff", "Welcome to the project", age=200)
        self._call("Too old", "not in the history", age=500, expected=False)
        self._call("Other team", "another workspace", age=1, workspace=_OTHER, expected=False)
        quiet = self._call("Nobody talked", "", age=1, expected=False)
        self.calls[quiet]["metaData"]["language"] = "zxx"

    # -- data ------------------------------------------------------------------------

    def _profile(self, profile: str, level: str, *people: str) -> None:
        self.profiles[profile] = {
            "id": profile,
            "name": f"Profile {profile}",
            "callsAccess": {"permissionLevel": level, "teamLeadIds": []},
            "privateCalls": True,
        }
        self.members[profile] = list(people)

    def _readers(self, *names: str) -> frozenset[str]:
        return frozenset(self.person(name) for name in names)

    def _call(
        self,
        title: str,
        words: str,
        *,
        age: int,
        private: bool = False,
        workspace: str = _SALES,
        expected: bool = True,
    ) -> str:
        number = str(7782342274025937900 + len(self.calls))
        title = self.own(title) if expected and age else title
        start = iso(self.now - timedelta(days=age))
        self.calls[number] = {
            "metaData": {
                "id": number,
                "url": f"https://app.gong.io/call?id={number}",
                "title": title,
                "scheduled": start,
                "started": start,
                "duration": 1200,
                "primaryUserId": _OLGA,
                "direction": "Conference",
                "system": "Zoom",
                "scope": "External",
                "media": "Video",
                "language": "eng",
                "workspaceId": workspace,
                "isPrivate": private,
            },
            "parties": [
                {
                    "id": "56825452554556",
                    "emailAddress": self.person("olga"),
                    "name": "Olga Stone",
                    "title": "Account Executive",
                    "userId": _OLGA,
                    "speakerId": "6432345678555530067",
                    "affiliation": "Internal",
                    "methods": ["Invitee", "Attendee"],
                },
                {
                    "id": "56825452554557",
                    "emailAddress": "buyer@customer.example.test",
                    "name": "Bert Buyer",
                    "speakerId": "6432345678555530068",
                    "affiliation": "External",
                    "phoneNumber": "+1 555 0100",
                    "methods": ["Attendee"],
                },
            ],
        }
        self.words[number] = words
        if expected:
            names = ("olga",) if private else ("olga", "mara", "adam")
            self.expected[number] = Expect(title, self._readers(*names), (title, words))
        return number

    def _expect(self, number: str, **changes: Any) -> None:
        old = self.expected[number]
        values = {"title": old.title, "readers": old.readers, "text": old.text, **changes}
        self.expected[number] = Expect(**values)

    def add_item(self, title: str, text: str) -> str:
        return self._call(title, text, age=0)

    def edit(self) -> None:
        """The end of the call is cut off."""
        words = self.own("We start in June, not in May")
        self.words[self.first] = words
        self.calls[self.first]["metaData"]["duration"] = 600
        self._expect(self.first, text=(words,))

    def rename(self) -> None:
        self.calls[self.first]["metaData"]["title"] = "Discovery 2"
        self._expect(self.first, title="Discovery 2", text=("Discovery 2",))

    def delete(self) -> None:
        del self.calls[self.second], self.expected[self.second]

    def access_lost(self) -> None:
        """One call becomes private, and Adam's account is closed."""
        self.calls[self.first]["metaData"]["isPrivate"] = True
        self.users[_ADAM]["active"] = False
        for number, want in list(self.expected.items()):
            names = {self.person("olga")} if number == self.first else set(want.readers)
            self._expect(number, readers=frozenset(names - {self.person("adam")}))

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("nobody else may know this")
        self.words[self.first] = secret
        meta = self.calls[self.first]["metaData"]
        meta["isPrivate"], meta["duration"] = True, 660
        self._expect(self.first, readers=self._readers("olga"), text=(secret,))
        return secret

    def add_sparse(self) -> None:
        """Only an id, a time, and one sentence by somebody unknown."""
        number = self._call("", "almost nothing known", age=1, expected=False)
        meta = self.calls[number]["metaData"]
        self.calls[number] = {
            "metaData": {name: meta[name] for name in ("id", "started")},
        }
        self.expected[number] = Expect("Gong call", "unknown", ("Speaker 1: almost nothing",))

    def add_odd(self) -> None:
        """A call without a word, and one Gong is still working on."""
        silent = self._call("Silent", "", age=1)
        working = self._call("Just ended", "later", age=1)
        self.unfinished.add(working)
        for number in (silent, working):
            self._expect(number, text=())

    # -- API ---------------------------------------------------------------------------

    @staticmethod
    def _error(status: int, *errors: str, **kwargs: Any) -> Answer:
        body = {"requestId": "4al018gzaztcr8nbukw", "errors": list(errors)}
        return Answer(status, json=body, **kwargs)

    def unauthorized(self) -> Answer:
        return self._error(401, "Invalid or expired access token")

    def rate_limited(self, seconds: int) -> Answer:
        return self._error(429, "Too many requests", headers={"retry-after": str(seconds)})

    def _records(self, shown: list[Any], total: int, following: str | None) -> dict[str, Any]:
        records = {"totalRecords": total, "currentPageSize": len(shown), "currentPageNumber": 0}
        return {**records, "cursor": following} if following else records

    def _chosen(self, call: Call) -> tuple[str, list[str], bool] | Answer:
        """The calls a filter names, or the error of the documentation."""
        chosen = dict(call.json["filter"])
        check(
            set(chosen) <= {"fromDateTime", "toDateTime", "workspaceId", "callIds"},
            "an unknown filter",
        )
        if "callIds" in chosen:
            ids = chosen["callIds"]
            check("workspaceId" not in chosen, "callIds and workspaceId exclude each other")
            check(ids and len(set(ids)) == len(ids), "callIds must be unique")
            if missing := [i for i in ids if i not in self.calls or i in self.unfinished]:
                return self._error(404, f"Calls not found or not processed: {missing}")
            return str(ids), list(ids), False
        first = datetime.fromisoformat(chosen["fromDateTime"])
        last = datetime.fromisoformat(chosen["toDateTime"])
        rows = [
            number
            for number, entry in self.calls.items()
            if first <= datetime.fromisoformat(entry["metaData"]["started"]) < last
            and entry["metaData"].get("workspaceId", _SALES) == chosen["workspaceId"]
        ]
        return str(chosen), rows, True

    @route("POST", "/v2/calls/extensive")
    def _calls_extensive(self, call: Call) -> Answer:
        check(set(call.json) <= {"cursor", "filter", "contentSelector"}, "an unknown field")
        fields = call.json.get("contentSelector", {}).get("exposedFields", {})
        check(set(fields) <= {"parties"}, "more than the participants is asked for")
        chosen = self._chosen(call)
        if isinstance(chosen, Answer):
            return chosen
        listing, rows, is_list = chosen
        if not rows:
            return self._error(404, _NOT_FOUND)
        shown, following = self.paging.cut(
            listing, rows, limit=100, token=call.json.get("cursor"), main=is_list and len(rows) > 2
        )
        calls = [
            self.calls[number]
            if fields.get("parties")
            else {"metaData": self.calls[number]["metaData"]}
            for number in shown
        ]
        records = self._records(shown, len(rows), following)
        return Answer(200, json={"requestId": "1", "records": records, "calls": calls})

    @route("POST", "/v2/calls/transcript")
    def _calls_transcript(self, call: Call) -> Answer:
        check(set(call.json) <= {"cursor", "filter"}, "an unknown field")
        chosen = self._chosen(call)
        if isinstance(chosen, Answer):
            return chosen
        listing, rows, _ = chosen
        shown, following = self.paging.cut(
            f"transcript-{listing}", rows, limit=100, token=call.json.get("cursor")
        )
        transcripts = [
            {
                "callId": number,
                "transcript": [
                    {
                        "speakerId": "6432345678555530067",
                        "topic": "Objections",
                        "sentences": [{"start": 460230, "end": 462343, "text": self.words[number]}],
                    }
                ]
                if self.words[number]
                else [],
            }
            for number in shown
        ]
        records = self._records(shown, len(rows), following)
        body = {"requestId": "1", "records": records, "callTranscripts": transcripts}
        return Answer(200, json=body)

    @route("GET", "/v2/users", optional=("cursor", "includeAvatars"))
    def _users(self, call: Call) -> Answer:
        shown, following = self.paging.cut(
            "users", list(self.users.values()), limit=100, token=call.query.get("cursor")
        )
        records = self._records(shown, len(self.users), following)
        return Answer(200, json={"requestId": "1", "records": records, "users": shown})

    @route("GET", "/v2/workspaces")
    def _workspaces(self, call: Call) -> Answer:
        rows = [
            {"id": _SALES, "name": "Sales", "description": ""},
            {"id": _OTHER, "name": "Support", "description": ""},
        ]
        return Answer(200, json={"requestId": "1", "workspaces": rows})

    @route("GET", "/v2/all-permission-profiles", query=("workspaceId",))
    def _profiles(self, call: Call) -> Answer:
        check(call.query["workspaceId"] == _SALES, "profiles of another workspace")
        return Answer(200, json={"requestId": "1", "profiles": list(self.profiles.values())})

    @route("GET", "/v2/permission-profile/users", query=("profileId",))
    def _profile_users(self, call: Call) -> Answer:
        profile = call.query["profileId"]
        check(profile in self.profiles, "an unknown profile")
        rows = [
            {"id": user, "emailAddress": self.users[user]["emailAddress"]}
            for user in self.members[profile]
            if self.users[user]["active"]
        ]
        return Answer(200, json={"requestId": "1", "users": rows})


SIMULATION = Gong
