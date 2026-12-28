"""A Guru workspace with two collections, connected with a user's email address and token."""
# ruff: noqa: RUF012

from __future__ import annotations

import base64
from typing import Any
from urllib.parse import quote

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Readers, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://developer.getguru.com/"
_HOST = "api.getguru.com"
_EVERYONE = ("vera", "olga", "nils")
_SHARES = ("PRIVATE", "TEAM", "PUBLIC")
_SORT = ("lastModified", "dateCreated", "title")


class UserToken(SignInServer):
    """The token of one user: no browser, no refresh, nothing to give back."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.renew()

    def renew(self) -> None:
        self.generation += 1
        self.access = f"simulated-placeholder-{self.tag}-{self.generation}-end"
        self.active = True

    def end_access(self) -> None:
        self.active = False

    def secrets(self) -> list[str]:
        return [
            f"simulated-placeholder-{self.tag}-{number}-end"
            for number in range(1, self.generation + 1)
        ]


class Guru(Service):
    key = "guru"
    docs = (
        f"{_DOCS}reference/authentication",
        f"{_DOCS}docs/paging",
        f"{_DOCS}docs/listing-cards",
        f"{_DOCS}reference/getv1searchquerysearchcardmgr",
        f"{_DOCS}reference/getv1cardsgetextendedfact",
        f"{_DOCS}reference/getv1cardsgetfactfolders",
        f"{_DOCS}reference/getv1collectionsgetcollections",
        f"{_DOCS}reference/getv1collectionsgetcollectionaccess",
        f"{_DOCS}reference/getv1foldersgetparentfolder",
        f"{_DOCS}reference/getv1foldersgeteffectivepermissions",
        f"{_DOCS}reference/getv1groupsgetgroupmembers",
    )
    api_hosts = frozenset({_HOST})
    settings = {"collections": ["col-help"]}
    pages = 3
    main_route = "search"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {"refresh": "a user token does not expire and has no refresh"}

    def __init__(self, name: str) -> None:
        self.sign_in = SignIn(
            docs=(f"{_DOCS}reference/authentication",),
            authorize_url="",
            token_url="",
            scopes=(),
            refresh_extra=None,
        )
        super().__init__(name)
        self.auth: UserToken = UserToken(name, self.sign_in)
        self.sign_in.keeps["service_account_json"] = self.key_fields()  # type: ignore[assignment]

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        return {"email": self.person("vera"), "user_token": wrong or self.auth.access}

    # -- sign-in -----------------------------------------------------------------------

    def knows(self, call: Call) -> bool:
        header = call.headers.get("authorization", "")
        if not header.startswith("Basic "):
            return False
        return base64.b64decode(header[6:]).decode().startswith(f"{self.person('vera')}:")

    def is_signed_in(self, call: Call) -> bool:
        pair = base64.b64encode(f"{self.person('vera')}:{self.auth.access}".encode()).decode()
        return self.auth.active and call.headers.get("authorization") == f"Basic {pair}"

    def unauthorized(self) -> Answer:
        return Answer(401, json={})

    def rate_limited(self, seconds: int) -> Answer:
        return Answer(429, headers={"retry-after": str(seconds)}, json={})

    # -- data ------------------------------------------------------------------------

    def seed(self) -> None:
        self.collections = [
            {"id": "col-help", "name": "Help", "homeBoardSlug": "home"},
            {"id": "col-people", "name": "People", "homeBoardSlug": "home2"},
        ]
        self.collection_groups = {"col-help": ["grp-all"], "col-people": ["grp-hr"]}
        self.members = {"grp-all": list(_EVERYONE), "grp-support": ["gino"], "grp-hr": ["vera"]}
        # id -> (title, parent); the home folder has no parent.
        self.folders: dict[str, tuple[str, str | None]] = {
            "fld-home": ("Home", None),
            "fld-guides": ("Guides", "fld-home"),
            "fld-partners": ("Partners", "fld-guides"),
        }
        self.grants = {"fld-partners": ["grp-support"]}
        self.cards: list[dict[str, Any]] = []
        self.broken: set[str] = set()
        self.first = self._card(self.own("Opening hours"), self.own("Nine to five"))
        self.second = self._card(
            self.own("Returns"), self.own("Two weeks"), folder="fld-partners", share="PUBLIC"
        )
        self.third = self._card(
            self.own("Salary bands"), self.own("Ask Olga"), share="PRIVATE", shared=("olga",)
        )
        self._card("Elsewhere", "another collection", collection="col-people")

    def _people(self, *names: str) -> frozenset[str]:
        return frozenset(self.person(name) for name in names)

    def _readers(self, card: dict[str, Any]) -> Readers:
        share = card.get("shareStatus")
        if share is None:
            return UNKNOWN
        allowed = {
            n for g in self.collection_groups[card["collection"]["id"]] for n in self.members[g]
        }
        if share == "PRIVATE":
            named = {card["originalOwner"]["email"]}
            named |= {entry["id"] for entry in card["collaborators"]}
            return frozenset(self.person(n) for n in allowed if self.person(n) in named)
        folder = card.get("folder")
        while folder:
            allowed |= {n for g in self.grants.get(folder, []) for n in self.members[g]}
            folder = self.folders[folder][1]
        return self._people(*allowed)

    def _expect(self, card: dict[str, Any], *text: str) -> None:
        item_id = card["id"]
        if card["collection"]["id"] != "col-help":
            return
        title = card.get("preferredPhrase") or f"Card {item_id}"
        parts = text or self.expected[item_id].text
        self.expected[item_id] = Expect(title, self._readers(card), tuple(parts))

    def _refresh(self) -> None:
        """Who reads each card after a change of members, folders, or sharing."""
        for card in self.cards:
            if card["id"] in self.expected:
                self._expect(card)

    def _time(self) -> str:
        return iso(self.tick() if hasattr(self, "first") else self.early())

    def _card(
        self,
        title: str,
        text: str,
        *,
        folder: str = "fld-guides",
        share: str = "TEAM",
        shared: tuple[str, ...] = (),
        collection: str = "col-help",
    ) -> str:
        number = f"card-{100 + len(self.cards)}"
        now = self._time()
        card = {
            "id": number,
            "preferredPhrase": title,
            "content": f"<h2>Answer</h2><p>{text}</p>",
            "slug": f"T{number}/a-card",
            "shareStatus": share,
            "verificationState": "TRUSTED",
            "collection": next(c for c in self.collections if c["id"] == collection),
            "folder": folder if share != "PRIVATE" else "",
            "tags": [{"id": "tag-1", "value": "faq"}],
            "originalOwner": {"email": self.person("vera"), "status": "ACTIVE"},
            "collaborators": [
                {"type": "user", "id": self.person(n), "user": self._user(n)} for n in shared
            ],
            "dateCreated": now,
            "lastModified": now,
        }
        self.cards.append(card)
        self._expect(card, text)
        return number

    def _find(self, item_id: str) -> dict[str, Any]:
        return next(card for card in self.cards if card["id"] == item_id)

    def add_item(self, title: str, text: str) -> str:
        return self._card(title, text)

    def _change(self, item_id: str, *text: str, **values: Any) -> None:
        card = self._find(item_id)
        card.update(values, lastModified=self._time())
        self._expect(card, *text)

    def edit(self) -> None:
        text = self.own("Ten to four")
        self._change(self.first, text, content=f"<p>{text}</p>")

    def rename(self) -> None:
        title = self.own("Another name")
        self._change(self.first, title, preferredPhrase=title)

    def move(self) -> None:
        """Into the folder that another group has a permission on."""
        self._change(self.first, folder="fld-partners")

    def delete(self) -> None:
        self.cards.remove(self._find(self.second))
        del self.expected[self.second]

    def access_lost(self) -> None:
        self.members["grp-all"] = ["vera", "nils"]
        self._refresh()

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("Secret price")
        self._change(
            self.first, secret, content=f"<p>{secret}</p>", shareStatus="PRIVATE", folder=""
        )
        return secret

    def add_sparse(self) -> None:
        text = self.own("no title")
        card = self._find(self._card("", text))
        for name in ("preferredPhrase", "slug", "shareStatus", "verificationState", "tags"):
            del card[name]
        for name in ("originalOwner", "collaborators", "dateCreated", "lastModified"):
            del card[name]
        card["folder"] = ""
        self._expect(card, text)

    def add_odd(self) -> None:
        odd = self._find(self._card(self.own("Odd"), self.own("readable")))
        odd["content"] = f"<p>{self.own('readable')}<script>bad()</script></b><table><tr><td>&nbsp;"
        broken = self._card(self.own("Broken"), "cannot be downloaded")
        self.broken.add(broken)
        self.expected[broken] = Expect(self.own("Broken"), self._people(*_EVERYONE))

    # -- API ---------------------------------------------------------------------------

    def _user(self, name: str) -> dict[str, Any]:
        return {
            "email": self.person(name),
            "firstName": name.title(),
            "lastName": "Test",
            "status": "ACTIVE",
            "userType": "USER",
        }

    def _folder(self, folder_id: str) -> dict[str, Any]:
        title, parent = self.folders[folder_id]
        return {"id": folder_id, "title": title, "home": parent is None}

    def _card_json(self, card: dict[str, Any], *, extended: bool) -> dict[str, Any]:
        hidden = {"folder"} if extended else {"folder", "collaborators"}
        found = {name: value for name, value in card.items() if name not in hidden}
        if card["folder"]:
            found["boards"] = [self._folder(card["folder"])]
        else:
            found["boards"] = []
        return found

    def _list(self, call: Call, rows: list[Any], *, limit: int, main: bool = False) -> Answer:
        listing = f"{call.path}"
        shown, token = self.paging.cut(
            listing, rows, limit=limit, token=call.query.get("token"), main=main
        )
        headers = {}
        if token:
            address = f"https://{_HOST}{call.path}?token={quote(token)}"
            headers["link"] = f'< {address}>; rel="next-page"'
        return Answer(200, json=shown, headers=headers)

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={})

    @route("GET", "/api/v1/collections", optional=("token",))
    def _collections(self, call: Call) -> Answer:
        return self._list(call, self.collections, limit=50)

    @route("GET", "/api/v1/collections/{number}/groups", optional=("token",))
    def _collection_access(self, call: Call, number: str) -> Answer:
        if number not in self.collection_groups:
            return self._missing()
        rows = [
            {"groupId": group, "groupName": group, "role": "MEMBER"}
            for group in self.collection_groups[number]
        ]
        return self._list(call, rows, limit=50)

    @route(
        "GET",
        "/api/v1/search/cardmgr",
        optional=("queryType", "sortField", "sortOrder", "maxResults", "token"),
    )
    def _search(self, call: Call) -> Answer:
        check(call.query.get("queryType", "cards") == "cards", "drafts are not published cards")
        check(call.query.get("sortField", "lastModified") in _SORT, "an unknown sort field")
        check(call.query.get("sortOrder", "DESC") in ("ASC", "DESC"), "an unknown order")
        size = int(call.query.get("maxResults", "50"))
        check(1 <= size <= 50, "at most 50 cards")
        rows = [self._card_json(card, extended=False) for card in self.cards]
        return self._list(call, rows, limit=size, main=True)

    @route("GET", "/api/v1/cards/{number}/extended")
    def _card_one(self, call: Call, number: str) -> Answer:
        found = [card for card in self.cards if card["id"] == number]
        if not found or number in self.broken:
            return self._missing()
        check(found[0].get("shareStatus", "TEAM") in _SHARES, "an unknown share status")
        return Answer(200, json=self._card_json(found[0], extended=True))

    @route("GET", "/api/v1/cards/{number}/folders")
    def _card_folders(self, call: Call, number: str) -> Answer:
        card = self._find(number)
        return Answer(200, json=[self._folder(card["folder"])] if card["folder"] else [])

    @route("GET", "/api/v1/folders/{number}/parent")
    def _parent(self, call: Call, number: str) -> Answer:
        parent = self.folders.get(number, ("", None))[1]
        return Answer(200, json=self._folder(parent)) if parent else self._missing()

    @route("GET", "/api/v1/folders/{number}/effectivepermissions")
    def _permissions(self, call: Call, number: str) -> Answer:
        boards = []
        folder: str | None = number
        while folder:
            rows = [
                {"id": f"{folder}-{group}", "role": "MEMBER", "group": {"id": group}}
                for group in self.grants.get(folder, [])
            ]
            boards.append({"boardId": folder, "permissions": rows})
            folder = self.folders[folder][1]
        return Answer(200, json={"boardPermissions": boards})

    @route("GET", "/api/v1/groups/{number}/members", optional=("token",))
    def _group(self, call: Call, number: str) -> Answer:
        if number not in self.members:
            return self._missing()
        rows = [{"id": f"m-{n}", "user": self._user(n)} for n in self.members[number]]
        return self._list(call, rows, limit=100)


SIMULATION = Guru
