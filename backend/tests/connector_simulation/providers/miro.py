"""A Miro team of an Enterprise organization: two chosen boards and one that is not."""
# ruff: noqa: RUF012

from __future__ import annotations

import time
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_TEAM, _OTHER_TEAM = "3000000000000000001", "3000000000000000002"
_ORG = "4000000000000000001"
_INTERNAL = "organization_internal_user"


class Miro(Service):
    key = "miro"
    docs = (
        "https://developers.miro.com/reference/get-boards",
        "https://developers.miro.com/reference/get-specific-board",
        "https://developers.miro.com/reference/get-items",
        "https://developers.miro.com/reference/get-board-members",
        "https://developers.miro.com/reference/get-document-item",
        "https://developers.miro.com/reference/enterprise-get-organization-members",
        "https://developers.miro.com/reference/enterprise-get-team-members",
        "https://developers.miro.com/reference/rate-limiting",
        "https://github.com/miroapp/api-clients/blob/main/packages/generator/spec.json",
    )
    sign_in = SignIn(
        docs=("https://developers.miro.com/docs/getting-started-with-oauth",),
        authorize_url="https://miro.com/oauth/authorize",
        token_url="https://api.miro.com/v1/oauth/token",
        scopes=("boards:read",),
        rotates=True,
        expires_in=3599,
        revoke=Revoke(
            "POST", "https://api.miro.com/v2/oauth/revoke", "access_json", gives_back=("access",)
        ),
        answer=lambda: {
            "team_id": _TEAM,
            "user_id": "1001",
            "scope": "boards:read identity:read organizations:read organizations:teams:read",
        },
        keeps={"team_id": _TEAM},
    )
    api_hosts = frozenset({"api.miro.com"})
    file_hosts = frozenset({"r.miro.com"})
    pages = 3
    main_route = "items"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }

    def seed(self) -> None:
        self.paging.cap = 2
        self.next_id = 7000
        self.people: dict[str, dict[str, Any]] = {}
        for number, (name, role, in_team) in enumerate(
            (
                ("olga", "organization_internal_admin", True),
                ("vera", _INTERNAL, True),
                ("tina", _INTERNAL, True),
                ("otto", _INTERNAL, False),
                ("gino", "organization_external_user", False),
                ("tom", "organization_team_guest_user", True),
            )
        ):
            user_id = str(1001 + number)
            self.people[name] = {"id": user_id, "role": role, "team": in_team, "active": True}
        self.boards: dict[str, dict[str, Any]] = {}
        self.items: dict[str, list[dict[str, Any]]] = {}
        self.members: dict[str, list[str]] = {}
        self.files: dict[str, bytes] = {}
        self.foreign: set[str] = set()
        self.closed: set[str] = set()
        self.first = self._board("Product", team="edit", members=("olga", "vera", "gino"))
        self.second = self._board("Research", organization="view", members=("olga",))
        secret = self._board("Secret", members=("olga",))
        self.settings = {"boards": [self.first, self.second]}
        self._text(secret, "sticky_note", "not chosen")
        goals = self._frame(self.first, "Goals", 0)
        self.sticky = self._text(
            self.first, "sticky_note", f"<p>{self.own('Ship the pilot')}</p>", goals
        )
        self.moving = self._text(self.first, "text", self.own("Call ten users"), goals)
        self.later = self._frame(self.first, "Later", 900)
        self._text(self.first, "shape", f"<p>{self.own('Dark <b>mode</b>')}</p>", self.later)
        self._add(
            self.first,
            "card",
            {"title": self.own("Pricing page"), "description": f"<p>{self.own('Draft it')}</p>"},
        )
        self.document = self._document(self.first, "Plan.txt", self.own("The plan").encode())
        self._text(self.second, "sticky_note", self.own("Users want less"))
        self._expect(self.first)
        self._expect(self.second)

    # -- data ------------------------------------------------------------------------

    def _number(self) -> str:
        self.next_id += 1
        return str(self.next_id)

    def _board(
        self,
        name: str,
        *,
        team: str = "private",
        organization: str = "private",
        members: tuple[str, ...],
    ) -> str:
        board_id = f"uXj{self.name}{self._number()}="
        self.boards[board_id] = {
            "id": board_id,
            "type": "board",
            "name": self.own(name),
            "description": "",
            "team": {"id": _TEAM, "name": "Design", "type": "team"},
            "viewLink": f"https://miro.com/app/board/{board_id}",
            "createdAt": iso(self.early()),
            "modifiedAt": iso(self.early()),
            "policy": {
                "permissionsPolicy": {"copyAccess": "anyone"},
                "sharingPolicy": {
                    "access": "view",
                    "teamAccess": team,
                    "organizationAccess": organization,
                    "inviteToAccountAndBoardLinkAccess": "no_access",
                },
            },
        }
        self.items[board_id] = []
        self.members[board_id] = list(members)
        return board_id

    def _add(
        self, board: str, kind: str, data: dict[str, Any], parent: str | None = None, y: int = 0
    ) -> str:
        item_id = self._number()
        item: dict[str, Any] = {
            "id": item_id,
            "type": kind,
            "data": data,
            "position": {"x": int(item_id) % 997, "y": y, "origin": "center"},
            "geometry": {"width": 100, "height": 40},
            "createdAt": iso(self.early()),
            "modifiedAt": iso(self.early()),
        }
        if parent:
            item["parent"] = {"id": parent}
        self.items[board].append(item)
        return item_id

    def _frame(self, board: str, title: str, y: int) -> str:
        return self._add(board, "frame", {"title": title, "type": "freeform"}, y=y)

    def _text(self, board: str, kind: str, text: str, parent: str | None = None) -> str:
        return self._add(board, kind, {"content": text}, parent)

    def _document(self, board: str, title: str, content: bytes) -> str:
        item_id = self._add(board, "document", {"title": title})
        data = self._item(board, item_id)["data"]
        data["documentUrl"] = (
            f"https://api.miro.com/v2/boards/{board}/resources/{item_id}?redirect=false"
        )
        self.files[item_id] = content
        self._expect_file(board, item_id)
        return item_id

    def _item(self, board: str, item_id: str) -> dict[str, Any]:
        return next(item for item in self.items[board] if item["id"] == item_id)

    def _readers(self, board: str) -> frozenset[str]:
        sharing = self.boards[board]["policy"]["sharingPolicy"]
        names = set(self.members[board])
        if sharing["teamAccess"] != "private":
            names |= {
                name
                for name, p in self.people.items()
                if p["team"] and p["role"] != "organization_team_guest_user"
            }
        if sharing["organizationAccess"] != "private":
            names |= {n for n, p in self.people.items() if p["role"].startswith(_INTERNAL[:21])}
        return frozenset(
            self.people[name]["id"]
            if self.people[name]["role"] == "organization_external_user"
            else self.person(name)
            for name in names
        )

    def _words(self, board: str) -> tuple[str, ...]:
        words = [self.boards[board]["name"]]
        for item in self.items[board]:
            data = item.get("data", {})
            if item["type"] == "frame":
                words.append(f"Frame: {data.get('title') or 'Untitled frame'}")
            elif item["type"] in ("sticky_note", "text", "shape", "card"):
                for name in ("content", "title", "description"):
                    text = str(data.get(name) or "")
                    for tag in ("<p>", "</p>", "<b>", "</b>"):
                        text = text.replace(tag, "")
                    words.append(text)
        return tuple(word for word in words if word)

    def _expect(self, board: str) -> None:
        self.expected[f"board:{board}"] = Expect(
            self.boards[board]["name"], self._readers(board), text=self._words(board)
        )

    def _expect_file(self, board: str, item_id: str) -> None:
        self.expected[f"file:{board}:{item_id}"] = Expect(
            self._item(board, item_id)["data"]["title"],
            self._readers(board),
            content=self.files[item_id],
        )

    def _expect_all(self, board: str) -> None:
        self._expect(board)
        for key in [key for key in self.expected if key.startswith(f"file:{board}:")]:
            old = self.expected[key]
            self.expected[key] = Expect(old.title, self._readers(board), content=old.content)

    def _forget_board(self, board: str) -> None:
        for key in [key for key in self.expected if key.split(":")[1] == board]:
            del self.expected[key]

    def _touch(self, board: str, item_id: str = "") -> None:
        now = iso(self.tick())
        self.boards[board]["modifiedAt"] = now
        if item_id:
            self._item(board, item_id)["modifiedAt"] = now

    def add_item(self, title: str, text: str) -> str:
        item_id = self._document(self.first, f"{title}.txt", text.encode())
        self._touch(self.first, item_id)
        return f"file:{self.first}:{item_id}"

    def edit(self) -> None:
        self._item(self.first, self.sticky)["data"]["content"] = self.own("Ship in May")
        self._touch(self.first, self.sticky)
        self._expect(self.first)

    def rename(self) -> None:
        self.boards[self.first]["name"] = self.own("Product 2027")
        self._touch(self.first)
        self._expect(self.first)

    def move(self) -> None:
        """A note into another frame, and the second board into another team."""
        self._item(self.first, self.moving)["parent"] = {"id": self.later}
        self._touch(self.first, self.moving)
        self.boards[self.second]["team"]["id"] = _OTHER_TEAM
        self._forget_board(self.second)

    def delete(self) -> None:
        self.items[self.first].remove(self._item(self.first, self.document))
        del self.expected[f"file:{self.first}:{self.document}"]
        del self.boards[self.second]
        self._forget_board(self.second)

    def access_lost(self) -> None:
        """A member leaves a board, and the signed-in person may not open the other one."""
        self.members[self.first].remove("gino")
        self._expect_all(self.first)
        self.closed.add(self.second)
        self._forget_board(self.second)

    def restricts(self) -> str:
        return f"board:{self.first}"

    def restrict(self) -> str:
        secret = self.own("Only for members")
        self.boards[self.first]["policy"]["sharingPolicy"]["teamAccess"] = "private"
        self._text(self.first, "sticky_note", secret)
        self._touch(self.first)
        self._expect_all(self.first)
        return secret

    def add_sparse(self) -> None:
        del self.boards[self.first]["description"]
        del self.boards[self.first]["viewLink"]
        frame = self._add(self.first, "frame", {})
        item_id = self._add(self.first, "sticky_note", {"content": "almost nothing"}, frame)
        for name in ("position", "geometry", "createdAt", "modifiedAt"):
            del self._item(self.first, item_id)[name]
        self.items[self.first].append({"id": self._number(), "type": "unknown"})
        self._expect(self.first)

    def add_odd(self) -> None:
        readers = self._readers(self.first)
        self._add(self.first, "document", {"title": "Deck.pptx"})
        self._add(self.first, "image", {"title": "Photo"})
        away = self._document(self.first, "Elsewhere.txt", b"not at Miro")
        self.foreign.add(away)
        self.expected[f"file:{self.first}:{away}"] = Expect("Elsewhere.txt", readers)
        huge = self._document(self.first, "Huge.txt", b"x" * (26 * 1024 * 1024))
        self.expected[f"file:{self.first}:{huge}"] = Expect("Huge.txt", readers)
        bare = self._document(self.first, "Bare.txt", b"no address")
        del self._item(self.first, bare)["data"]["documentUrl"]
        self.expected[f"file:{self.first}:{bare}"] = Expect("Bare.txt", readers)
        self._text(self.first, "sticky_note", "")
        self._expect(self.first)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        headers = {
            "X-RateLimit-Limit": "100000",
            "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": str(int(time.time()) + seconds),
        }
        return Answer(429, headers=headers, json={"status": 429, "code": "tooManyRequests"})

    @staticmethod
    def _error(status: int, code: str) -> Answer:
        return Answer(status, json={"status": status, "code": code, "type": "error"})

    def unauthorized(self) -> Answer:
        return self._error(401, "tokenNotProvided")

    def _open(self, board: str) -> Answer | None:
        if board not in self.boards:
            return self._error(404, "boardNotFound")
        return self._error(403, "insufficientPermissions") if board in self.closed else None

    def _page(self, listing: str, rows: list[Any], call: Call, *, main: bool = False) -> Answer:
        limit = int(call.query.get("limit", "10"))
        found, cursor = self.paging.cut(
            listing, rows, limit=limit, token=call.query.get("cursor"), main=main
        )
        body: dict[str, Any] = {"data": found, "limit": limit, "size": len(found)}
        if cursor:
            body["cursor"] = cursor
        return Answer(200, json={**body, "total": len(rows), "type": "cursor-list"})

    def _numbered(self, listing: str, rows: list[Any], call: Call) -> Answer:
        limit, offset = int(call.query.get("limit", "20")), int(call.query.get("offset", "0"))
        check(1 <= limit <= 50, "limit is 1 to 50")
        found, _ = self.paging.numbered(listing, rows, limit=limit, start=offset)
        body = {"data": found, "total": len(rows), "size": len(found), "offset": offset}
        return Answer(200, json={**body, "limit": limit, "type": "list"})

    @route("GET", "/v2/boards", query=("team_id",), optional=("limit", "offset", "sort"))
    def _list_boards(self, call: Call) -> Answer:
        check(call.query["team_id"] == _TEAM, "the token is for one team")
        return self._numbered("boards", list(self.boards.values()), call)

    @route("GET", "/v2/boards/{board}")
    def _get_board(self, call: Call, board: str) -> Answer:
        return self._open(board) or Answer(200, json=self.boards[board])

    @route("GET", "/v2/boards/{board}/items", optional=("limit", "cursor", "type"))
    def _items(self, call: Call, board: str) -> Answer:
        check(10 <= int(call.query.get("limit", "10")) <= 50, "limit is 10 to 50")
        if refused := self._open(board):
            return refused
        return self._page(f"items:{board}", self.items[board], call, main=True)

    @route("GET", "/v2/boards/{board}/members", optional=("limit", "offset"))
    def _board_members(self, call: Call, board: str) -> Answer:
        if refused := self._open(board):
            return refused
        found = [
            {
                "id": self.people[name]["id"],
                "name": name,
                "role": "owner" if name == "olga" else "editor",
                "type": "board_member",
            }
            for name in self.members[board]
        ]
        return self._numbered(f"members:{board}", found, call)

    @route("GET", "/v1/oauth-token")
    def _token_context(self, call: Call) -> Answer:
        named = {"name": "Design", "type": "object"}
        return Answer(
            200,
            json={
                "type": "oAuthToken",
                "organization": {**named, "id": _ORG},
                "team": {**named, "id": _TEAM},
                "user": {**named, "id": "1001"},
                "createdBy": {**named, "id": "1001"},
                "scopes": ["boards:read"],
            },
        )

    @route("GET", "/v2/orgs/{org}/members", optional=("limit", "cursor", "active", "role"))
    def _org_members(self, call: Call, org: str) -> Answer:
        check(org == _ORG, "another organization")
        check(1 <= int(call.query.get("limit", "100")) <= 100, "limit is 1 to 100")
        found = [
            {
                "id": p["id"],
                "email": self.person(name),
                "role": p["role"],
                "active": p["active"],
                "license": "full",
                "type": "organization-member",
            }
            for name, p in self.people.items()
        ]
        return self._page("org", found, call)

    @route("GET", "/v2/orgs/{org}/teams/{team}/members", optional=("limit", "cursor", "role"))
    def _team_members(self, call: Call, org: str, team: str) -> Answer:
        check(org == _ORG, "another organization")
        if team != _TEAM:
            return self._error(404, "teamNotFound")
        found = [
            {"id": p["id"], "role": "member", "teamId": team, "type": "team-member"}
            for p in self.people.values()
            if p["team"]
        ]
        return self._page("team", found, call)

    @route("GET", "/v2/boards/{board}/documents/{item}")
    def _get_document(self, call: Call, board: str, item: str) -> Answer:
        return self._open(board) or Answer(200, json=self._item(board, item))

    @route("GET", "/v2/boards/{board}/resources/{item}", query=("redirect",))
    def _resource(self, call: Call, board: str, item: str) -> Answer:
        check(call.query["redirect"] == "false", "without it the answer is a redirect")
        host = "files.example.test" if item in self.foreign else "r.miro.com"
        url = f"https://{host}/-{self.name}-/{item}?Expires=1&Signature=short"
        return self._open(board) or Answer(200, json={"url": url, "type": "document"})

    @route("GET", "/{owner}/{item}", query=("Expires", "Signature"), host="r.miro.com")
    def _bytes(self, call: Call, owner: str, item: str) -> Answer:
        check(owner == f"-{self.name}-", "another customer's file")
        return Answer(200, content=self.files[item])


SIMULATION = Miro
