"""A GitBook organization with spaces, a collection, and published sites, read with an API token.

Written from the API reference: a token is sent as a bearer token, lists hand out ``next.page``,
``limit`` is at most 1000, and ``permissions/aggregate`` lists who has a role on a space.
"""
# ruff: noqa: RUF012

from __future__ import annotations

import time
from typing import Any

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import (
    PUBLIC,
    Arrives,
    Expect,
    Readers,
    Service,
    millis,
)
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://gitbook.com/docs/developers/gitbook-api"
_REF = f"{_DOCS}/api-reference"
_HOST = "api.gitbook.com"
_APP = "https://app.gitbook.com"
_LIST = ("page", "limit")


class PersonalToken(SignInServer):
    """A token from the developer settings: no browser, no refresh."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.renew()

    def renew(self) -> None:
        self.generation += 1
        self.access = self._token(self.generation)

    def _token(self, generation: int) -> str:
        return f"simulated-placeholder-{self.tag}-{generation}-end"

    def end_access(self) -> None:
        self.access = "revoked"

    def secrets(self) -> list[str]:
        return [self._token(number) for number in range(1, self.generation + 1)]


class GitBook(Service):
    key = "gitbook"
    docs = (
        f"{_DOCS}/authentication",
        f"{_DOCS}/pagination",
        f"{_DOCS}/rate-limiting",
        f"{_DOCS}/errors",
        f"{_REF}/organizations/get-the-list-of-organizations-for-the-currently-authenticated-user",
        f"{_REF}/organizations/organization-members/list-all-organization-members",
        f"{_REF}/spaces/list-all-spaces-in-an-organization",
        f"{_REF}/collections/list-all-collections",
        f"{_REF}/spaces/space-permissions/list-all-space-users-permissions",
        f"{_REF}/spaces/space-content/list-all-pages-in-a-space-with-their-hierarchy-and-metadata",
        f"{_REF}/spaces/space-content/get-a-single-page-from-a-space-by-its-id",
        f"{_REF}/docs-sites/list-all-documentation-sites-in-an-organization",
        f"{_REF}/docs-sites/site-structure/get-the-full-navigation-structure-of-a-site",
    )
    api_hosts = frozenset({_HOST})
    settings = {"sources": ["space:sp-help", "collection:col-team", "space:sp-web"]}
    pages = 5
    main_route = "spaces"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {"refresh": "an API token has no refresh"}

    def __init__(self, name: str) -> None:
        self.sign_in = SignIn(
            docs=(f"{_DOCS}/authentication",),
            authorize_url="",
            token_url="",
            scopes=(),
            refresh_extra=None,
        )
        super().__init__(name)
        # Lists come in pages of two, so that paging is used.
        self.paging.cap = self.page_size
        self.auth: PersonalToken = PersonalToken(name, self.sign_in)
        self.sign_in.keeps["api_token"] = self.auth.access

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        return {"api_token": wrong or self.auth.access}

    def rate_limited(self, seconds: int) -> Answer:
        headers = {
            "x-ratelimit-limit": "5000",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-reset": str(int(time.time()) + seconds),
        }
        return Answer(429, headers=headers, json={"error": {"code": 429, "message": "wait"}})

    # -- the account ---------------------------------------------------------------

    def seed(self) -> None:
        self.org = f"org-{self.name}"
        self.people = {"vera": False, "olga": False, "gino": False, "dora": "admin"}
        self.spaces: dict[str, dict[str, Any]] = {}
        self.roles: dict[str, list[str]] = {}
        self.tree: dict[str, list[dict[str, Any]]] = {}
        self.bodies: dict[str, str] = {}
        self.broken: set[str] = set()
        # What an administrator of the organization gets to see of a site.
        manages = {"admin": True, "viewAdaptiveSchema": True}
        self.sites = [
            {"id": "site-web", "visibility": "public", "published": True, "permissions": manages},
            {"id": "site-link", "visibility": "share-link", "published": True},
        ]
        # The help space is on the public site too, in a section only some visitors see.
        self.site_spaces = {"site-web": ["sp-web", "sp-help"], "site-link": ["sp-team"]}
        self.conditions = {"sp-help": "visitor.claims.staff"}
        self._space("sp-help", "Help", ["vera", "olga", "dora"])
        self._space("sp-team", "Team handbook", ["vera", "gino"], parent="col-team")
        self._space("sp-web", "Public docs", ["vera"])
        self._space("sp-other", "Elsewhere", ["vera"])
        self.first = self._page("sp-help", "pg-1", "Opening hours", "Nine to five")
        group = {"id": "pg-group", "type": "group", "title": "Guides", "pages": []}
        self.tree["sp-help"].append(group)
        self.second = self._page("sp-help", "pg-2", "Returns", "Two weeks", into=group["pages"])
        self._page("sp-help", "pg-3", "Shipping", "Three days", into=group["pages"])
        self._page("sp-team", "pg-4", "Holidays", "Ask early")
        self._page("sp-web", "pg-5", "Welcome", "Hello world")
        self._page("sp-other", "pg-6", "Not chosen", "unused")

    def _space(
        self, space_id: str, title: str, names: list[str], parent: str | None = None
    ) -> None:
        self.spaces[space_id] = {
            "object": "space",
            "id": space_id,
            "title": self.own(title),
            "organization": self.org,
            "visibility": "in-collection" if parent else "private",
            "revision": f"rev-{space_id}-1",
            "updatedAt": millis(self.early()),
            "urls": {"app": f"{_APP}/o/{self.org}/s/{space_id}/"},
            **({"parent": parent} if parent else {}),
        }
        self.roles[space_id] = names
        self.tree[space_id] = []

    def _page(
        self,
        space_id: str,
        page_id: str,
        title: str,
        text: str,
        *,
        into: list[dict[str, Any]] | None = None,
    ) -> str:
        item_id = f"{space_id}:{page_id}"
        title, text = self.own(title), self.own(text)
        node = {
            "id": page_id,
            "type": "document",
            "title": title,
            "slug": page_id,
            "path": page_id,
            "pages": [],
            "createdAt": millis(self.early()),
            "updatedAt": millis(self.early()),
            "urls": {"app": f"{_APP}/o/{self.org}/s/{space_id}/{page_id}"},
        }
        (self.tree[space_id] if into is None else into).append(node)
        self.bodies[page_id] = text
        if space_id != "sp-other":
            self.expected[item_id] = Expect(title, self._readers(space_id), (text,))
        return item_id

    def _readers(self, space_id: str) -> Readers:
        if space_id == "sp-web":
            return PUBLIC
        return frozenset(
            self.person(name) for name in self.roles[space_id] if self.people[name] is False
        )

    def _find(self, item_id: str) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
        space_id, page_id = item_id.split(":")
        lists = [self.tree[space_id]]
        while lists:
            nodes = lists.pop()
            for node in nodes:
                if node["id"] == page_id:
                    return space_id, node, nodes
                lists.append(node.get("pages", []))
        raise AssertionError(item_id)

    def _changed(self, space_id: str) -> None:
        """A change request was merged: the space has a new revision."""
        space = self.spaces[space_id]
        number = int(space["revision"].rsplit("-", 1)[1]) + 1
        space["revision"] = f"rev-{space_id}-{number}"
        space["updatedAt"] = millis(self.tick())

    def _expect_space(self, space_id: str) -> None:
        for item_id, expect in list(self.expected.items()):
            if item_id.startswith(f"{space_id}:"):
                self.expected[item_id] = Expect(expect.title, self._readers(space_id), expect.text)

    # -- changes -------------------------------------------------------------------

    def add_item(self, title: str, text: str) -> str:
        page_id = f"pg-{100 + len(self.bodies)}"
        node = {"id": page_id, "type": "document", "title": title, "pages": []}
        node["updatedAt"] = millis(self.tick())
        self.tree["sp-help"].append(node)
        self.bodies[page_id] = text
        self._changed("sp-help")
        item_id = f"sp-help:{page_id}"
        self.expected[item_id] = Expect(title, self._readers("sp-help"), (text,))
        return item_id

    def _rewrite(self, item_id: str, *, title: str = "", text: str = "") -> None:
        space_id, node, _ = self._find(item_id)
        expect = self.expected[item_id]
        node["title"] = title or node["title"]
        node["updatedAt"] = millis(self.tick())
        if text:
            self.bodies[node["id"]] = text
        self._changed(space_id)
        parts = (text,) if text else expect.text
        self.expected[item_id] = Expect(node["title"], expect.readers, parts)

    def edit(self) -> None:
        self._rewrite(self.first, text=self.own("Ten to four"))

    def rename(self) -> None:
        self._rewrite(self.first, title=self.own("Another name"))

    def move(self) -> None:
        """Into the group of guides."""
        space_id, node, nodes = self._find(self.first)
        nodes.remove(node)
        next(n for n in self.tree[space_id] if n["id"] == "pg-group")["pages"].append(node)
        self._changed(space_id)

    def delete(self) -> None:
        space_id, node, nodes = self._find(self.second)
        nodes.remove(node)
        self._changed(space_id)
        del self.expected[self.second]

    def access_lost(self) -> None:
        self.roles["sp-help"].remove("olga")
        self._expect_space("sp-help")

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("Secret price")
        self.roles["sp-help"].remove("olga")
        self._rewrite(self.first, text=secret)
        self._expect_space("sp-help")
        return secret

    def add_sparse(self) -> None:
        title, text = self.own("Bare"), self.own("no optional field")
        self.tree["sp-help"].append({"id": "pg-bare", "type": "document", "title": title})
        self.bodies["pg-bare"] = text
        self._changed("sp-help")
        self.expected["sp-help:pg-bare"] = Expect(title, self._readers("sp-help"), (text,))

    def add_odd(self) -> None:
        nodes = self.tree["sp-help"]
        nodes.append({"id": "pg-link", "type": "link", "title": "Away", "target": {"url": "x"}})
        nodes.append({"id": "pg-api", "type": "computed", "title": "API", "computed": {}})
        title = self.own("Broken")
        nodes.append({"id": "pg-broken", "type": "document", "title": title, "pages": []})
        self.broken.add("pg-broken")
        self._changed("sp-help")
        self.expected["sp-help:pg-broken"] = Expect(title, self._readers("sp-help"))

    # -- API -----------------------------------------------------------------------

    def _list(self, call: Call, rows: list[Any], *, main: bool = False) -> Answer:
        limit = int(call.query.get("limit", "100"))
        check(0 <= limit <= 1000, "limit is at most 1000")
        shown, token = self.paging.cut(
            call.path, rows, limit=limit, token=call.query.get("page"), main=main
        )
        answer: dict[str, Any] = {"items": shown, "count": len(rows)}
        if token:
            answer["next"] = {"page": token}
        return Answer(200, json=answer)

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"error": {"code": 404, "message": "not found"}})

    def _user(self, name: str) -> dict[str, Any]:
        return {
            "object": "user",
            "id": f"user-{name}",
            "displayName": name.title(),
            "email": self.person(name),
        }

    @route("GET", "/v1/orgs", optional=_LIST)
    def _orgs(self, call: Call) -> Answer:
        return self._list(call, [{"object": "organization", "id": self.org, "title": "Acme"}])

    @route("GET", "/v1/orgs/{org}/members", optional=_LIST)
    def _members(self, call: Call, org: str) -> Answer:
        check(org == self.org, "an unknown organization")
        rows = [
            {"object": "member", "role": "read", "disabled": disabled, "user": self._user(name)}
            for name, disabled in self.people.items()
        ]
        return self._list(call, rows)

    @route("GET", "/v1/orgs/{org}/spaces", optional=_LIST)
    def _spaces(self, call: Call, org: str) -> Answer:
        check(org == self.org, "an unknown organization")
        return self._list(call, list(self.spaces.values()), main=True)

    @route("GET", "/v1/orgs/{org}/collections", optional=(*_LIST, "nested"))
    def _collections(self, call: Call, org: str) -> Answer:
        check(org == self.org, "an unknown organization")
        row = {"object": "collection", "id": "col-team", "title": "Team", "organization": org}
        return self._list(call, [row])

    @route("GET", "/v1/orgs/{org}/sites", optional=_LIST)
    def _sites(self, call: Call, org: str) -> Answer:
        check(org == self.org, "an unknown organization")
        return self._list(call, [{"object": "site", **site} for site in self.sites])

    def _site_space(self, space: str) -> dict[str, Any]:
        return {"object": "site-space", "draft": False, "space": self.spaces[space]}

    def _section(self, space: str, condition: str = "") -> dict[str, Any]:
        row = {"object": "site-section", "id": f"sec-{space}", "title": "S", "draft": False}
        if condition:
            row["condition"] = condition
        return {**row, "siteSpaces": [self._site_space(space)]}

    @route("GET", "/v1/orgs/{org}/sites/{site}/structure")
    def _structure(self, call: Call, org: str, site: str) -> Answer:
        check(org == self.org, "an unknown organization")
        if site not in self.site_spaces:
            return self._missing()
        nodes = [
            self._section(s, self.conditions.get(s, ""))
            for s in self.site_spaces[site]
            if s in self.spaces
        ]
        return Answer(200, json={"type": "sections", "structure": nodes})

    @route("GET", "/v1/spaces/{space}")
    def _one_space(self, call: Call, space: str) -> Answer:
        found = self.spaces.get(space)
        return Answer(200, json=found) if found else self._missing()

    @route("GET", "/v1/spaces/{space}/permissions/aggregate", optional=_LIST)
    def _aggregate(self, call: Call, space: str) -> Answer:
        if space not in self.roles:
            return self._missing()
        rows = [{"permission": "read", "user": self._user(n)} for n in self.roles[space]]
        return self._list(call, rows)

    @route("GET", "/v1/spaces/{space}/content/pages")
    def _tree(self, call: Call, space: str) -> Answer:
        if space not in self.tree:
            return self._missing()
        return Answer(200, json={"pages": self.tree[space]})

    @route("GET", "/v1/spaces/{space}/content/page/{page}", query=("format",))
    def _content(self, call: Call, space: str, page: str) -> Answer:
        check(call.query["format"] in ("document", "markdown"), "an unknown format")
        if space not in self.tree or page in self.broken:
            return self._missing()
        try:
            _, node, _ = self._find(f"{space}:{page}")
        except AssertionError:
            return self._missing()
        return Answer(200, json={**node, "markdown": self.bodies.get(page, "")})


SIMULATION = GitBook
