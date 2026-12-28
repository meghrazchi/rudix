"""A Confluence Cloud site."""
# ruff: noqa: RUF012

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from tests.connector_simulation.providers.jira import atlassian_sign_in
from tests.connector_simulation.service import PUBLIC, Arrives, Expect, Readers, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://developer.atlassian.com/cloud/confluence"
# The account of the signed-in person; CQL dates are read in its time zone.
_ZONE = ZoneInfo("Pacific/Auckland")
_EXPANDS = {
    "body.storage",
    "version",
    "space",
    "ancestors",
    "metadata.labels",
    "history",
    "container",
    "restrictions.read.restrictions.user",
    "restrictions.read.restrictions.group",
}
_V1, _V2 = "/ex/confluence/{cloud}/wiki/rest/api", "/ex/confluence/{cloud}/wiki/api/v2"
# Kinds of principals in the two lists of a space (openapi-v2: SpacePermissionAssignment).
_VIEW = {"key": "read", "targetType": "space"}
_ORDER = " ORDER BY lastModified ASC"
_TERMS = {
    "type": re.compile(r'type = "(page|comment)"'),
    "space": re.compile(r'space\.key in \("(\w+)"\)'),
    "since": re.compile(r'lastModified >= "(\d{4}-\d\d-\d\d \d\d:\d\d)"'),
    "label": re.compile(r'\(label = "(\w+)"\)'),
    "id": re.compile(r"id = (\d+)"),
    "ids": re.compile(r"id in \(([\d, ]+)\)"),
}


class Confluence(Service):
    key = "confluence"
    docs = (
        "https://dac-static.atlassian.com/cloud/confluence/swagger.v3.json",
        "https://dac-static.atlassian.com/cloud/confluence/openapi-v2.v3.json",
        "https://community.developer.atlassian.com/t/new-confluence-v2-content-permissions-rest-apis/103298",
        "https://support.atlassian.com/confluence-cloud/docs/what-are-user-classes/",
        f"{_DOCS}/change-notice-moderize-search-rest-apis/",
        f"{_DOCS}/cql-fields/",
        f"{_DOCS}/rate-limiting/",
    )
    sign_in = atlassian_sign_in(
        (
            "read:confluence-content.all",
            "search:confluence",
            "read:space:confluence",
            "read:space.permission:confluence",
            "read:content.metadata:confluence",
            "read:folder:confluence",
            "read:confluence-groups",
            "read:user:confluence",
            "read:confluence-user",
            "offline_access",
        )
    )
    api_hosts = frozenset({"api.atlassian.com"})
    pages = 6
    main_route = "search"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.full,
        "delete": Arrives.full,
        "access_lost": Arrives.next,
    }
    narrows = True

    def seed(self) -> None:
        self.settings = {
            "space_keys": [f"{self.name}.atlassian.net/DOC"],
            "cql_filter": 'label = "docs"',
            "include_comments": True,
        }
        self.cloud = f"{sum(self.name.encode()):08d}-6666-7777-8888-999999999999"
        self.content: dict[str, dict[str, Any]] = {}
        self.seeded = False
        # Account -> its state; Atlassian often hides the address.
        self.users = {
            name: self._user(name, **more)
            for name, more in {
                "vera": {"mail": True},
                "olga": {},
                "paul": {"mail": True},
                "gina": {"guest": True},
                "sam": {"status": "inactive"},
                "robot": {"kind": "app"},
                "noah": {"mail": True},
            }.items()
        }
        # Noah has an Atlassian account but no access to Confluence.
        self.groups = {
            "g-use": ["vera", "olga", "paul", "gina", "sam", "robot"],
            "g-team": ["vera", "olga", "sam", "robot", "noah"],
            "g-lead": ["vera"],
        }
        self.may_use = {"user": ["g-use"], "admin": [], "site-admin": []}
        self.spaces = {"5": "DOC", "6": "HR"}
        # Who may view a space, by permission and by role.
        self.viewers: dict[str, list[tuple[str, str]]] = {
            "5": [("group", "g-team"), ("user", "account-paul")],
            "6": [("user", "account-noah")],
        }
        self.assigned: dict[str, list[tuple[str, str, str]]] = {"5": [], "6": []}
        self.roles = {
            "r-view": ["read/space", "create/comment"],
            "r-other": ["create/comment"],
        }
        self.has_roles = False
        self.anonymous = False
        # Content id -> who may view it: people and groups.
        self.limits: dict[str, tuple[set[str], set[str]]] = {}
        self.folders: dict[str, dict[str, Any]] = {}
        self.parents: dict[str, str] = {}
        self.first = self._page("Handbook", self.own("How we work"))
        self.second = self._page("Holidays", self.own("Thirty days"), parent=self.first)
        self.limits[self.second] = ({"account-paul"}, {"g-lead"})
        self.travel = self._page("Travel", self.own("By train"))
        self._page("Empty", "")
        self._page("Moving", self.own("Boxes"))
        self._page("Not marked", "without the label", label="draft")
        self._page("Not chosen", "in another space", space="HR")
        self._comment(self.first, self.own("Very helpful"))
        self._comment(self.second, self.own("Only thirty?"))
        self._comment(str(int(self.first) + 5), "on a page that is not synced", wanted=False)
        blog = {"id": "77", "type": "blogpost", "title": "News"}
        self._comment("77", "below a blog post", wanted=False, container=blog)
        self.update_readers()
        self.seeded = True

    # -- people ----------------------------------------------------------------------

    def _user(
        self,
        name: str,
        *,
        mail: bool = False,
        guest: bool = False,
        status: str = "active",
        kind: str = "atlassian",
    ) -> dict[str, Any]:
        return {
            "accountId": f"account-{name}",
            "accountType": kind,
            "accountStatus": status,
            "email": self.person(name) if mail else "",
            "isGuest": guest,
        }

    def _of_group(self, group: str) -> set[str]:
        return {f"account-{name}" for name in self.groups.get(group, [])}

    def _can_use(self) -> set[str]:
        return {
            account
            for groups in self.may_use.values()
            for group in groups
            for account in self._of_group(group)
        }

    def _above(self, content: str) -> list[str]:
        """The parent first, then what is above it."""
        found = []
        while parent := self.parents.get(content):
            found.append(parent)
            content = parent
        return found

    def _open_to_the_web(self, space: str) -> bool:
        return self.anonymous and ("role", "ANONYMOUS") in self.viewers[space]

    def _viewers(self, space: str) -> set[str]:
        """How Confluence decides who may view a space."""
        by_role = {(kind, who) for kind, who, role in self.assigned[space] if self.has_roles}
        allowed = {entry for entry in self.viewers[space] if entry not in by_role}
        for kind, who, role in self.assigned[space] if self.has_roles else []:
            if "read/space" in self.roles[role]:
                allowed.add((kind, who))
        people = set()
        for kind, who in allowed:
            if kind == "user":
                people.add(who)
            elif kind == "group":
                people |= self._of_group(who)
            elif who == "all-licensed-users":
                people |= self._can_use() - {"account-gina"}
        return self._can_use() if self._open_to_the_web(space) else people

    def readers(self, page: str) -> Readers:
        space = str(self.content[page]["space"]["id"])
        limits = [self.limits[c] for c in (page, *self._above(page)) if c in self.limits]
        if self._open_to_the_web(space) and not limits:
            return PUBLIC
        people = self._viewers(space) & self._can_use()
        for users, groups in limits:
            people &= users.union(*(self._of_group(group) for group in groups))
        return frozenset(
            user["email"] or user["accountId"]
            for user in self.users.values()
            if user["accountId"] in people
            and (user["accountType"], user["accountStatus"]) == ("atlassian", "active")
        )

    def update_readers(self) -> None:
        for item_id, want in self.expected.items():
            comment = item_id.startswith("comment-")
            entry = self.content[item_id.removeprefix("comment-")]
            page = str(entry["container"]["id"]) if comment else item_id
            self.expected[item_id] = Expect(want.title, self.readers(page), want.text, want.content)

    def access_lost(self) -> None:
        self.groups["g-team"].remove("olga")
        self.update_readers()

    def restricts(self) -> str:
        return self.travel

    def restrict(self) -> str:
        secret = self.own("Only for the lead")
        self.limits[self.travel] = (set(), {"g-lead"})
        self._change(self.travel, body={"storage": {"value": f"<p>{secret}</p>"}})
        self._expect(self.travel, secret)
        self.update_readers()
        return secret

    # -- data ------------------------------------------------------------------------

    def _add(self, kind: str, title: str, text: str, **more: Any) -> str:
        entry_id = str(sum(self.name.encode()) * 1000 + len(self.content))
        moment = iso(self.tick() if self.seeded else self.early())
        person = {"accountId": "a1", "displayName": "Olga"}
        self.content[entry_id] = {
            "id": entry_id,
            "type": kind,
            "status": "current",
            "title": title,
            "version": {"number": 1, "when": moment, "by": person, "minorEdit": False},
            "history": {"createdDate": moment, "createdBy": person, "latest": True},
            "body": {"storage": {"value": f"<p>{text}</p>", "representation": "storage"}},
            "_links": {"webui": f"/spaces/DOC/{kind}s/{entry_id}"},
            **more,
        }
        return entry_id

    def _page(
        self,
        title: str,
        text: str,
        *,
        space: str = "DOC",
        label: str = "docs",
        parent: str | None = None,
    ) -> str:
        above = []
        for entry in reversed([parent, *self._above(parent)] if parent else []):
            # The search names only pages.
            if entry in self.content:
                above.append({"id": entry, "type": "page", "title": self.content[entry]["title"]})
        labels = {"results": [{"prefix": "global", "name": label, "id": "1", "label": label}]}
        page = self._add(
            "page",
            title,
            text,
            space={"id": 5 if space == "DOC" else 6, "key": space, "name": space},
            ancestors=above,
            metadata={"labels": labels},
        )
        if parent:
            self.parents[page] = parent
        if space == "DOC" and label == "docs":
            self._expect(page, text)
        return page

    def folder(self, title: str, parent: str | None = None) -> str:
        """Not listed, and not among the ancestors the search names."""
        folder = str(900_000_000 + len(self.folders))
        self.folders[folder] = {"id": folder, "title": title}
        if parent:
            self.parents[folder] = parent
        return folder

    def _comment(
        self,
        page: str,
        text: str,
        *,
        wanted: bool = True,
        container: dict[str, Any] | None = None,
    ) -> str:
        above = container or self.content[page]
        comment = self._add(
            "comment",
            f"Re: {above['title']}",
            text,
            space={"id": 5, "key": "DOC", "name": "DOC"},
            container={name: above.get(name) for name in ("id", "type", "title")},
        )
        if wanted:
            # The sync engine makes no document of a comment: only its title can be found.
            title = f"Comment by Olga on page {page}: {text}"
            self.expected[f"comment-{comment}"] = Expect(title, self.readers(page))
        return comment

    def _expect(self, page: str, text: str) -> None:
        content = text.encode() if text else None
        title = self.content[page]["title"]
        self.expected[page] = Expect(title, self.readers(page), content=content)

    def _change(self, entry_id: str, **values: Any) -> None:
        entry = self.content[entry_id]
        number = entry["version"]["number"] + 1
        version = {**entry["version"], "number": number, "when": iso(self.tick())}
        entry.update(values, version=version)

    def add_item(self, title: str, text: str) -> str:
        return self._page(title, text)

    def new(self) -> None:
        super().new()
        self._comment(self.first, self.own("One more question"))

    def edit(self) -> None:
        for number, page in enumerate((self.first, self.second, self.travel)):
            text = self.own(f"Version two of {number}")
            self._change(page, body={"storage": {"value": f"<p>{text}</p>"}})
            self._expect(page, text)

    def rename(self) -> None:
        self._change(self.first, title=self.own("Guide"))
        self._expect(self.first, self.own("How we work"))

    def _forget(self, page: str) -> None:
        del self.expected[page]
        for entry_id, entry in self.content.items():
            if (entry.get("container") or {}).get("id") == page:
                self.expected.pop(f"comment-{entry_id}", None)

    def move(self) -> None:
        """To a space that was not chosen; its comments go with it."""
        self.content[self.second]["space"] = {"id": 6, "key": "HR", "name": "HR"}
        for entry in self.content.values():
            if (entry.get("container") or {}).get("id") == self.second:
                entry["space"] = {"id": 6, "key": "HR", "name": "HR"}
        self._forget(self.second)

    def delete(self) -> None:
        self._forget(self.first)
        for entry_id, entry in list(self.content.items()):
            if entry_id == self.first or (entry.get("container") or {}).get("id") == self.first:
                del self.content[entry_id]
        # Confluence moves what was below a deleted page one level up.
        del self.parents[self.second]
        self.content[self.second]["ancestors"] = []
        self.update_readers()

    def add_sparse(self) -> None:
        page = self._page("Bare", self.own("Only a body"))
        for name in ("history", "version", "ancestors", "metadata", "_links"):
            self.content[page][name] = None if name != "metadata" else {"labels": {"results": []}}
        self.content[page]["bare"] = True

    def add_odd(self) -> None:
        page = self._page("Broken", self.own("<b>never closed <ac:image"))
        self.content[page]["body"] = {"storage": None}
        self.expected[page] = Expect("Broken", self.readers(page))
        long = (self.own("many words") + " ") * 40_000
        page = self._page("Long", "")
        self.content[page]["body"] = {"storage": {"value": f"<p>{long}</p>"}}
        self.expected[page] = Expect("Long", self.readers(page), (self.own("many words"),))

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        headers = {"Retry-After": str(seconds), "RateLimit-Reason": "conf-tenant-based"}
        return Answer(429, json={"message": "Rate limit exceeded"}, headers=headers)

    def unauthorized(self) -> Answer:
        return Answer(401, json={"code": 401, "message": "Unauthorized"})

    @route("GET", "/oauth/token/accessible-resources")
    def _sites(self, call: Call) -> Answer:
        site = {
            "id": self.cloud,
            "name": self.name,
            "url": f"https://{self.name}.atlassian.net",
            "scopes": list(self.sign_in.scopes),
        }
        return Answer(200, json=[site])

    def serves(self, call: Call) -> bool:
        """A site has its own path on the shared host."""
        path = call.path.startswith((f"/ex/confluence/{self.cloud}/", "/oauth/"))
        return super().serves(call) and (path or call.host == "auth.atlassian.com")

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"statusCode": 404, "message": "not found"})

    def _cursored(self, call: Call, name: str, rows: list[Any]) -> Answer:
        """A list of version 2: the next page is a relative link with a cursor."""
        limit = int(call.query.get("limit", "25"))
        check(1 <= limit <= 250, "limit is between 1 and 250")
        page, following = self.paging.cut(name, rows, limit=limit, token=call.query.get("cursor"))
        links = {"base": f"https://{self.name}.atlassian.net/wiki"}
        if following:
            path = call.path.split("/wiki", 1)[1]
            links["next"] = f"/wiki{path}?limit={limit}&cursor={following}"
        return Answer(200, json={"results": page, "_links": links})

    def _started(self, call: Call, rows: list[Any]) -> Answer:
        """A list of version 1: ``start`` and ``limit``, at most 200 entries."""
        start, limit = int(call.query.get("start", "0")), int(call.query.get("limit", "200"))
        check(0 < limit <= 200, "the limit of a page")
        limit = min(limit, self.paging.cap)
        page = rows[start : start + limit]
        body = {"results": page, "start": start, "limit": limit, "size": len(page), "_links": {}}
        return Answer(200, json=body)

    @route("GET", f"{_V2}/spaces", optional=("limit", "cursor", "status"))
    def _spaces(self, call: Call, cloud: str) -> Answer:
        check(call.query.get("status") in (None, "current", "archived", "trashed"), "status")
        rows = [
            {"id": number, "key": key, "name": f"Space {key}", "type": "global"}
            for number, key in self.spaces.items()
        ]
        return self._cursored(call, "spaces", rows)

    @route("GET", f"{_V2}/spaces/{{space}}/permissions", optional=("limit", "cursor"))
    def _permissions(self, call: Call, cloud: str, space: str) -> Answer:
        if space not in self.spaces:
            return self._missing()
        rows = [
            {"id": str(n), "principal": {"type": kind, "id": who}, "operation": _VIEW}
            for n, (kind, who) in enumerate(self.viewers[space])
        ]
        other = {"key": "create", "targetType": "page"}
        extra = {"id": "99", "principal": {"type": "group", "id": "g-use"}, "operation": other}
        return self._cursored(call, f"permissions {space}", [*rows, extra])

    @route("GET", f"{_V2}/spaces/{{space}}/role-assignments", optional=("limit", "cursor"))
    def _assignments(self, call: Call, cloud: str, space: str) -> Answer:
        if not self.has_roles or space not in self.spaces:
            return self._missing()
        kinds = {"user": "USER", "group": "GROUP", "role": "ACCESS_CLASS"}
        rows = [
            {"principal": {"principalType": kinds[kind], "principalId": who}, "roleId": role}
            for kind, who, role in self.assigned[space]
        ]
        return self._cursored(call, f"assignments {space}", rows)

    @route("GET", f"{_V2}/space-roles", optional=("limit", "cursor"))
    def _space_roles(self, call: Call, cloud: str) -> Answer:
        rows = [
            {"id": role, "type": "SYSTEM", "name": role, "spacePermissions": allowed}
            for role, allowed in self.roles.items()
        ]
        return self._cursored(call, "roles", rows)

    @route("GET", f"{_V1}/user/anonymous", optional=("expand",))
    def _anonymous(self, call: Call, cloud: str) -> Answer:
        check(call.query.get("expand") == "operations", "an unknown expansion")
        entry = {"operation": "use", "targetType": "application"}
        body = {"type": "anonymous", "operations": [entry] if self.anonymous else []}
        return Answer(200, json=body)

    @route("GET", f"{_V2}/pages/{{page}}/ancestors", optional=("limit",))
    def _ancestors(self, call: Call, cloud: str, page: str) -> Answer:
        if page not in self.content:
            return self._missing()
        rows = [
            {"id": entry, "type": "folder" if entry in self.folders else "page"}
            for entry in reversed(self._above(page))
        ]
        return self._cursored(call, f"ancestors {page}", rows)

    @route("GET", f"{_V2}/folders/{{folder}}/restriction-state")
    def _folder_state(self, call: Call, cloud: str, folder: str) -> Answer:
        if folder not in self.folders:
            return self._missing()
        state = "VIEW_RESTRICTED" if folder in self.limits else "OPEN"
        return Answer(200, json={"state": state})

    @route(
        "GET",
        f"{_V2}/folders/{{folder}}/permissions",
        optional=("limit", "cursor", "operation"),
    )
    def _folder_permissions(self, call: Call, cloud: str, folder: str) -> Answer:
        check(call.query.get("operation") in (None, "read", "update"), "an unknown operation")
        users, groups = self.limits[folder]
        rows = [
            {"operation": "read", "principal": {"principalType": kind, "principalId": who}}
            for kind, ids in (("user", users), ("group", groups))
            for who in sorted(ids)
        ]
        return self._cursored(call, f"folder {folder}", rows)

    @route("GET", f"{_V1}/group", optional=("start", "limit", "accessType"))
    def _groups(self, call: Call, cloud: str) -> Answer:
        kind = call.query.get("accessType")
        check(kind in (None, "user", "admin", "site-admin"), "an unknown access type")
        ids = self.may_use[kind] if kind else list(self.groups)
        return self._started(call, [{"type": "group", "id": g, "name": g} for g in ids])

    @route("GET", f"{_V1}/group/{{group}}/membersByGroupId", optional=("start", "limit"))
    def _members(self, call: Call, cloud: str, group: str) -> Answer:
        if group not in self.groups:
            return self._missing()
        shown = ("accountId", "accountType", "email", "isGuest")
        rows = [{key: self.users[name][key] for key in shown} for name in self.groups[group]]
        return self._started(call, rows)

    @route("POST", f"{_V2}/users-bulk")
    def _users_bulk(self, call: Call, cloud: str) -> Answer:
        asked = (call.json or {}).get("accountIds")
        check(isinstance(asked, list) and 1 <= len(asked) <= 250, "1 to 250 accounts")
        shown = ("accountId", "accountType", "accountStatus", "email")
        rows = [
            {key: user[key] for key in shown}
            for user in self.users.values()
            if user["accountId"] in asked
        ]
        return Answer(200, json={"results": rows})

    def _limits_of(self, content: str) -> dict[str, Any]:
        users, groups = self.limits.get(content, (set(), set()))
        found = {
            "user": [{"type": "known", "accountId": user} for user in sorted(users)],
            "group": [{"type": "group", "id": group, "name": group} for group in sorted(groups)],
        }
        lists = {
            kind: {"results": rows, "start": 0, "limit": 200, "size": len(rows)}
            for kind, rows in found.items()
        }
        return {"read": {"operation": "read", "restrictions": lists}}

    @route(
        "GET",
        "/ex/confluence/{cloud}/wiki/rest/api/content/search",
        query=("cql",),
        optional=("cqlcontext", "expand", "cursor", "limit"),
    )
    def _search(self, call: Call, cloud: str) -> Answer:
        check(cloud == self.cloud, "a site of somebody else")
        cql, limit = call.query["cql"], int(call.query.get("limit", "25"))
        check(0 < limit <= 100, "the limit of a page")
        expands = {name for name in call.query.get("expand", "").split(",") if name}
        check(expands <= _EXPANDS, "an unknown expansion")
        rows = self._matching(cql)
        page, following = self.paging.cut(
            cql, rows, limit=limit, token=call.query.get("cursor"), main="lastModified ASC" in cql
        )
        links = {"base": f"https://{self.name}.atlassian.net/wiki", "context": "/wiki"}
        if following:
            query = str(call.request.url.copy_merge_params({"cursor": following})).split("?")[1]
            links["next"] = f"/rest/api/content/search?{query}"
        tops = {name.split(".")[0] for name in expands}
        hidden = {name.split(".")[0] for name in _EXPANDS} - tops
        results = [
            {k: v for k, v in entry.items() if k not in hidden and k != "bare"}
            | ({"restrictions": self._limits_of(entry["id"])} if "restrictions" in tops else {})
            for entry in page
        ]
        body = {"results": results, "start": 0, "limit": limit, "size": len(page), "_links": links}
        return Answer(200, json=body)

    def _matching(self, cql: str) -> list[dict[str, Any]]:
        rest = cql.removesuffix(_ORDER)
        found: dict[str, str] = {}
        for term in rest.split(" AND "):
            named = {name: match for name, p in _TERMS.items() if (match := p.fullmatch(term))}
            check(len(named) == 1, f"CQL that Confluence does not know: {term}")
            name, match = named.popitem()
            found[name] = match[1]
        rows = []
        for entry in self.content.values():
            when = (entry["version"] or {}).get("when") or "2030-01-01T00:00:00Z"
            changed = datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone(_ZONE)
            labels = ((entry.get("metadata") or {}).get("labels") or {}).get("results", [])
            wanted = {
                "type": found.get("type") in (None, entry["type"]),
                "space": found.get("space") in (None, entry["space"]["key"]),
                "since": f"{changed:%Y-%m-%d %H:%M}" >= found.get("since", ""),
                "label": "label" not in found
                or "bare" in entry
                or found["label"] in [label["name"] for label in labels],
                "id": found.get("id") in (None, entry["id"]),
                "ids": "ids" not in found or entry["id"] in found["ids"].split(", "),
            }
            if all(wanted.values()):
                rows.append(entry)
        return sorted(rows, key=lambda entry: (entry["version"] or {}).get("when", ""))


SIMULATION = Confluence
