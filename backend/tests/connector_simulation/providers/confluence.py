"""A Confluence Cloud site."""
# ruff: noqa: RUF012

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from tests.connector_simulation.providers.jira import atlassian_sign_in
from tests.connector_simulation.service import NOT_REPORTED, Arrives, Expect, Service, iso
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
}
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
        f"{_DOCS}/change-notice-moderize-search-rest-apis/",
        f"{_DOCS}/cql-fields/",
        f"{_DOCS}/rate-limiting/",
    )
    sign_in = atlassian_sign_in(
        (
            "read:confluence-content.all",
            "read:confluence-space.summary",
            "read:confluence-content.summary",
            "read:confluence-user",
            "search:confluence",
            "readonly:content.attachment:confluence",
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
    }
    unsupported = {"access_lost": "the connector does not report who may open a page"}

    def seed(self) -> None:
        self.settings = {
            "space_keys": ["DOC"],
            "cql_filter": 'label = "docs"',
            "include_comments": True,
        }
        self.cloud = f"{sum(self.name.encode()):08d}-6666-7777-8888-999999999999"
        self.content: dict[str, dict[str, Any]] = {}
        self.seeded = False
        self.first = self._page("Handbook", self.own("How we work"))
        self.second = self._page("Holidays", self.own("Thirty days"), parent=self.first)
        self._page("Travel", self.own("By train"))
        self._page("Empty", "")
        self._page("Moving", self.own("Boxes"))
        self._page("Not marked", "without the label", label="draft")
        self._page("Not chosen", "in another space", space="HR")
        self._comment(self.first, self.own("Very helpful"))
        self._comment(self.second, self.own("Only thirty?"))
        self._comment(str(int(self.first) + 5), "on a page that is not synced", wanted=False)
        blog = {"id": "77", "type": "blogpost", "title": "News"}
        self._comment("77", "below a blog post", wanted=False, container=blog)
        self.seeded = True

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
        above = [{"id": parent, "type": "page", "title": "Handbook"}] if parent else []
        labels = {"results": [{"prefix": "global", "name": label, "id": "1", "label": label}]}
        page = self._add(
            "page",
            title,
            text,
            space={"id": 5, "key": space, "name": space},
            ancestors=above,
            metadata={"labels": labels},
        )
        if space == "DOC" and label == "docs":
            self._expect(page, text)
        return page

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
            self.expected[f"comment-{comment}"] = Expect(title, NOT_REPORTED)
        return comment

    def _expect(self, page: str, text: str) -> None:
        content = text.encode() if text else None
        title = self.content[page]["title"]
        self.expected[page] = Expect(title, NOT_REPORTED, content=content)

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
        for number, page in enumerate((self.first, self.second)):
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

    def add_sparse(self) -> None:
        page = self._page("Bare", self.own("Only a body"))
        for name in ("history", "version", "ancestors", "metadata", "_links"):
            self.content[page][name] = None if name != "metadata" else {"labels": {"results": []}}
        self.content[page]["bare"] = True

    def add_odd(self) -> None:
        page = self._page("Broken", self.own("<b>never closed <ac:image"))
        self.content[page]["body"] = {"storage": None}
        self.expected[page] = Expect("Broken", NOT_REPORTED)
        long = (self.own("many words") + " ") * 40_000
        page = self._page("Long", "")
        self.content[page]["body"] = {"storage": {"value": f"<p>{long}</p>"}}
        self.expected[page] = Expect("Long", NOT_REPORTED, (self.own("many words"),))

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
            {k: v for k, v in entry.items() if k not in hidden and k != "bare"} for entry in page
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
