"""A Jira Cloud site."""
# ruff: noqa: RUF012

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

API = "/ex/jira/{cloud}/rest/api/3"
_ZONE = "Asia/Tehran"
_BODY = {"jql", "fields", "maxResults", "nextPageToken"}
_JQL = re.compile(r"\((\(project in \([\d, ]+\) AND updated >= \"[^\"]+\"\)(?: OR )?)+\)")
_WINDOW = re.compile(r"project in \(([\d, ]+)\) AND updated >= \"(\d{4}-\d\d-\d\d \d\d:\d\d)\"")


def atlassian_sign_in(scopes: tuple[str, ...]) -> SignIn:
    """The page shows JSON bodies; the discovery document names form fields for the client."""
    return SignIn(
        docs=(
            "https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/",
            "https://auth.atlassian.com/.well-known/openid-configuration",
        ),
        authorize_url="https://auth.atlassian.com/authorize",
        token_url="https://auth.atlassian.com/oauth/token",
        scopes=scopes,
        authorize_extra={"audience": "api.atlassian.com", "prompt": "consent"},
        body="json",
        rotates=True,
        # Only the address is published (openid-configuration), so the body is that of RFC 7009.
        revoke=Revoke("POST", "https://auth.atlassian.com/oauth/revoke", "form"),
        answer=lambda: {"scope": " ".join(scopes)},
    )


def adf(*texts: str) -> dict[str, Any]:
    paragraphs = [{"type": "paragraph", "content": [{"type": "text", "text": t}]} for t in texts]
    return {"type": "doc", "version": 1, "content": paragraphs}


class Jira(Service):
    key = "jira"
    docs = (
        "https://developer.atlassian.com/cloud/jira/platform/swagger-v3.v3.json",
        "https://developer.atlassian.com/cloud/jira/platform/rate-limiting/",
    )
    sign_in = atlassian_sign_in(
        (
            "read:jira-work",
            "read:jira-user",
            "read:group:jira",
            "read:user:jira",
            "read:avatar:jira",
            "read:issue-security-level:jira",
            "read:project-role:jira",
            "read:field:jira",
            "offline_access",
        )
    )
    api_hosts = frozenset({"api.atlassian.com"})
    pages = 4
    main_route = "search"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.full,
        "delete": Arrives.full,
        "access_lost": Arrives.next,
    }

    def seed(self) -> None:
        self.settings = {
            "project_keys": [f"{self.name}.atlassian.net/ABC"],
            "include_attachments": True,
        }
        self.cloud = f"{sum(self.name.encode()):08d}-2222-3333-4444-555555555555"
        self.issues: list[dict[str, Any]] = []
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.files: dict[str, bytes] = {}
        self.groups = {
            "g1": [self._user("vera", mail=True), self._user("olga")],
            "g2": [self._user("vera", mail=True)],
        }
        everyone = frozenset({self.person("vera"), "account-olga"})
        self.readers: dict[str | None, frozenset[str]] = {
            None: everyone,
            "31": frozenset({self.person("vera")}),
        }
        self.first = self._issue("Printer is broken", self.own("It smokes"))
        self.second = self._issue("Salary question", self.own("Only for HR"), level="31")
        busy = self._issue("Long discussion", self.own("See below"), talk=25)
        self.expected[busy] = Expect(
            self.expected[busy].title,
            everyone,
            (self.own("See below"), self.own("answer 0"), self.own("answer 24")),
        )
        self._file(self.first, "Report.txt", self.own("smoke report"))
        self._issue("Door", self.own("It squeaks"))
        self._issue("Window", self.own("It is open"))
        self._issue("Not chosen", "another project", project="11")

    # -- data ------------------------------------------------------------------------

    def _user(self, name: str, *, mail: bool = False) -> dict[str, Any]:
        entry = {
            "accountId": f"account-{name}",
            "accountType": "atlassian",
            "displayName": name.title(),
            "active": True,
        }
        return {**entry, "emailAddress": self.person(name)} if mail else entry

    def _find(self, item_id: str) -> dict[str, Any]:
        return next(i for i in self.issues if i["id"] == item_id.removeprefix("issue:"))

    def _time(self) -> str:
        moment = self.tick() if hasattr(self, "first") else self.early()
        return iso(moment).replace("Z", ".000+0000")

    def _issue(
        self, title: str, text: str, *, project: str = "10", level: str | None = None, talk: int = 0
    ) -> str:
        number = 1000 + len(self.issues) + 1
        key = "ABC" if project == "10" else "XYZ"
        now = self._time()
        issue = {
            "id": str(number),
            "key": f"{key}-{number}",
            "fields": {
                "summary": title,
                "issuetype": {"name": "Bug"},
                "status": {"name": "Open", "statusCategory": {"key": "new"}},
                "project": {"id": project, "key": key, "name": "Alphabet"},
                "description": adf(text),
                "reporter": self._user("rita"),
                "assignee": None,
                "created": now,
                "updated": now,
                "security": {"id": level, "name": "HR"} if level else None,
                "issuerestriction": {"issuerestrictions": {}},
                "attachment": [],
                "labels": [],
            },
        }
        self.issues.append(issue)
        self.comments[str(number)] = [
            {
                "id": str(n),
                "author": self._user("olga"),
                "body": adf(self.own(f"answer {n}")),
                "created": now,
                "jsdPublic": True,
            }
            for n in range(talk)
        ]
        item_id = f"issue:{number}"
        if project == "10":
            shown = f"{key}-{number}: {' '.join(title.split())}"
            self.expected[item_id] = Expect(shown, self.readers[level], (text,))
        return item_id

    def _file(self, item_id: str, name: str, text: str, *, size: int | None = None) -> str:
        number = str(7000 + len(self.files))
        self.files[number] = text.encode()
        self._find(item_id)["fields"]["attachment"].append(
            {
                "id": number,
                "filename": name,
                "size": len(text.encode()) if size is None else size,
                "mimeType": "text/plain",
                "created": self._time(),
            }
        )
        if size is None:
            self.expected[f"attachment:{number}"] = Expect(
                name, self.expected[item_id].readers, content=text.encode()
            )
        return number

    def add_item(self, title: str, text: str) -> str:
        return self._issue(title, text)

    def _touch(self, item_id: str, **fields: Any) -> None:
        self._find(item_id)["fields"].update(updated=self._time(), **fields)

    def edit(self) -> None:
        self._touch(self.first, description=adf(self.own("It is on fire")))
        old = self.expected[self.first]
        self.expected[self.first] = Expect(old.title, old.readers, (self.own("It is on fire"),))

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("Olga did it")
        level = {"id": "31", "name": "HR"}
        self._touch(self.first, description=adf(secret), security=level)
        for item_id, want in self.expected.items():
            if item_id in (self.first, "attachment:7000"):
                text = (secret,) if item_id == self.first else want.text
                self.expected[item_id] = Expect(want.title, self.readers["31"], text, want.content)
        return secret

    def rename(self) -> None:
        self._touch(self.first, summary="Printer is gone")
        old = self.expected[self.first]
        key = self._find(self.first)["key"]
        self.expected[self.first] = Expect(f"{key}: Printer is gone", old.readers, old.text)

    def move(self) -> None:
        """Into a project that is not chosen."""
        issue = self._find(self.second)
        self._touch(self.second, project={"id": "11", "key": "XYZ", "name": "Other"})
        issue["key"] = "XYZ-1"
        del self.expected[self.second]

    def delete(self) -> None:
        self.issues.remove(self._find(self.second))
        del self.expected[self.second]

    def access_lost(self) -> None:
        self.groups["g1"] = self.groups["g1"][:1]
        for item_id, want in self.expected.items():
            readers = frozenset(want.readers) - {"account-olga"}
            self.expected[item_id] = Expect(want.title, readers, want.text, want.content)

    def add_sparse(self) -> None:
        fields = self._find(self._issue("Sparse", "almost nothing known"))["fields"]
        for name in ("reporter", "attachment", "labels"):
            del fields[name]
        fields["issuetype"] = None

    def add_odd(self) -> None:
        odd = self._issue("Odd", self.own("still readable"))
        strange = {"type": "newKind", "attrs": None, "content": [{"type": "text"}]}
        self._find(odd)["fields"]["description"]["content"] += [strange, {}]
        self._file(odd, "Huge.txt", "small in truth", size=10**12)
        self._file(odd, "Photo.png", "", size=0)
        broken = self._file(odd, "Broken.txt", "cannot be downloaded")
        del self.files[broken]
        self.files["0"] = b""
        want = self.expected[f"attachment:{broken}"]
        self.expected[f"attachment:{broken}"] = Expect(want.title, want.readers)

    # -- API ---------------------------------------------------------------------------

    def serves(self, call: Call) -> bool:
        """A site has its own path on the shared host."""
        path = call.path.startswith((f"/ex/jira/{self.cloud}/", "/oauth/"))
        return super().serves(call) and (path or call.host == "auth.atlassian.com")

    def rate_limited(self, seconds: int) -> Answer:
        headers = {
            "retry-after": str(seconds),
            "x-ratelimit-limit": "100",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-reset": "2026-01-01T00:00Z",
            "ratelimit-reason": "jira-burst-based",
        }
        return Answer(429, headers=headers, json={"errorMessages": ["Rate limit exceeded."]})

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"errorMessages": ["not found"], "errors": {}})

    def _list(self, call: Call, name: str, rows: list[Any], key: str = "values") -> Answer:
        start, limit = int(call.query["startAt"]), int(call.query["maxResults"])
        check(0 < limit <= 100, "maxResults is at most 100")
        shown, more = self.paging.numbered(name, rows, limit=limit, start=start)
        body = {key: shown, "startAt": start, "maxResults": limit, "total": len(rows)}
        if key == "values":
            body["isLast"] = not more
        return Answer(200, json=body)

    @route("GET", "/oauth/token/accessible-resources")
    def _sites(self, call: Call) -> Answer:
        site = {
            "id": self.cloud,
            "name": self.name,
            "url": f"https://{self.name}.atlassian.net",
            "scopes": list(self.sign_in.scopes),
            "avatarUrl": "https://site-admin-avatar-cdn.example.test/240/flag.png",
        }
        return Answer(200, json=[site])

    @route("GET", f"{API}/myself")
    def _myself(self, call: Call, cloud: str) -> Answer:
        return Answer(200, json={**self._user("admin"), "timeZone": _ZONE})

    @route("GET", f"{API}/project/search", query=("startAt", "maxResults", "orderBy"))
    def _projects(self, call: Call, cloud: str) -> Answer:
        check(call.query["orderBy"] in {"key", "+key", "-key"}, "orderBy is unknown")
        rows = [
            {"id": number, "key": key, "name": f"Project {key}"}
            for number, key in (("10", "ABC"), ("11", "XYZ"), ("12", "ZZZ"))
        ]
        return self._list(call, "projects", rows)

    @route("GET", f"{API}/project/{{project}}")
    def _project(self, call: Call, cloud: str, project: str) -> Answer:
        if project not in {"10", "ABC"}:
            return self._missing()
        lead = self._user("lea")
        return Answer(200, json={"id": "10", "key": "ABC", "simplified": False, "lead": lead})

    @route("GET", f"{API}/project/{{project}}/permissionscheme", query=("expand",))
    def _scheme(self, call: Call, cloud: str, project: str) -> Answer:
        holders = ("EDIT_ISSUES", {"type": "anyone"}), ("BROWSE_PROJECTS", self._holder("g1"))
        grants = [{"id": 1, "permission": name, "holder": holder} for name, holder in holders]
        body: dict[str, Any] = {"id": 5, "name": "Scheme"}
        return Answer(200, json={**body, "permissions": grants})

    @staticmethod
    def _holder(group: str) -> dict[str, Any]:
        return {"type": "group", "parameter": f"name of {group}", "value": group}

    @route("GET", f"{API}/project/{{project}}/issuesecuritylevelscheme")
    def _levels(self, call: Call, cloud: str, project: str) -> Answer:
        return Answer(200, json={"id": 7, "name": "Levels", "levels": [{"id": "31"}]})

    @route("GET", f"{API}/issuesecurityschemes/7/members", query=("startAt", "maxResults"))
    def _level_members(self, call: Call, cloud: str) -> Answer:
        row = {"id": 1, "issueSecurityLevelId": 31, "holder": self._holder("g2")}
        return self._list(call, "level members", [row])

    @route("GET", f"{API}/group/member", query=("groupId", "startAt", "maxResults"))
    def _members(self, call: Call, cloud: str) -> Answer:
        group = call.query["groupId"]
        check(int(call.query["maxResults"]) <= 50, "maxResults is at most 50")
        return self._list(call, f"members {group}", self.groups[group])

    @route("POST", f"{API}/search/jql")
    def _search(self, call: Call, cloud: str) -> Answer:
        body = call.json
        check(set(body) <= _BODY, f"unknown search fields {sorted(set(body) - _BODY)}")
        check(1 <= body["maxResults"] <= 5000, "maxResults is at most 5000")
        jql, _, order = body["jql"].partition(" ORDER BY ")
        check(order == "created ASC, key ASC", f"an unknown order {order!r}")
        check(_JQL.fullmatch(jql), f"JQL the simulation cannot read: {jql}")
        rows = []
        for projects, since in _WINDOW.findall(jql):
            ids = set(projects.split(", "))
            start = datetime.fromisoformat(since).replace(tzinfo=ZoneInfo(_ZONE))
            rows += [
                issue
                for issue in self.issues
                if issue["fields"]["project"]["id"] in ids
                and datetime.fromisoformat(issue["fields"]["updated"]) >= start
            ]
        shown, following = self.paging.cut(
            f"search {body['jql']}",
            [self._shown(issue, body["fields"]) for issue in rows],
            limit=body["maxResults"],
            token=body.get("nextPageToken"),
            main=True,
        )
        answer: dict[str, Any] = {"issues": shown, "isLast": following is None}
        return Answer(200, json={**answer, **({"nextPageToken": following} if following else {})})

    def _shown(self, issue: dict[str, Any], names: list[str]) -> dict[str, Any]:
        comments = self.comments[issue["id"]]
        known = {**issue["fields"], "comment": {"comments": comments[:20], "total": len(comments)}}
        return {**issue, "fields": {name: known[name] for name in names if name in known}}

    @route("GET", f"{API}/issue/{{issue}}", query=("fields",))
    def _one_issue(self, call: Call, cloud: str, issue: str) -> Answer:
        found = [entry for entry in self.issues if entry["id"] == issue]
        if not found:
            return self._missing()
        return Answer(200, json=self._shown(found[0], call.query["fields"].split(",")))

    @route(
        "GET",
        f"{API}/issue/{{issue}}/comment",
        query=("startAt", "maxResults"),
        optional=("orderBy",),
    )
    def _all_comments(self, call: Call, cloud: str, issue: str) -> Answer:
        check(call.query.get("orderBy", "created") in {"created", "+created", "-created"}, "order")
        return self._list(call, f"comments {issue}", self.comments[issue], "comments")

    @route("GET", f"{API}/attachment/content/{{file}}", query=("redirect",))
    def _content(self, call: Call, cloud: str, file: str) -> Answer:
        check(call.query["redirect"] == "false", "a redirect leads to another host")
        if file not in self.files:
            return self._missing()
        return Answer(200, content=self.files[file])


SIMULATION = Jira
