"""One Trello Workspace, read with an API key and a token instead of a sign-in in the browser.

Written from the Trello REST documentation: every call is a GET to api.trello.com with the
``Authorization: OAuth oauth_consumer_key="...", oauth_token="..."`` header.
"""
# ruff: noqa: RUF012

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import PUBLIC, Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_GUIDES = "https://developer.atlassian.com/cloud/trello/guides/rest-api"
_REST = "https://developer.atlassian.com/cloud/trello/rest"

WORKSPACE = "a" * 24
OTHER = "b" * 24
ADMIN, VERA, TIM, LEA, GONE, INVITED = (f"{number:024x}" for number in range(11, 17))
ROADMAP, DEALS, HANDBOOK, SECRET = (f"{number:024x}" for number in range(101, 105))
_PEOPLE = {ADMIN: "Olga", VERA: "Vera", TIM: "Tim", LEA: "Lea"}


class ApiToken(SignInServer):
    """An API key of a Power-Up and a user token that does not expire."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.renew()

    def renew(self) -> None:
        """The administrator makes another token."""
        self.generation += 1
        # Placeholders in the form of a key and a token, made here and good nowhere else.
        self.key = f"SIMULATEDKEY{self.tag}{self.generation}"
        self.access = self._token(self.generation)
        self.active = True

    def _token(self, generation: int) -> str:
        return f"simulated-placeholder-token-{self.tag}-{generation}-end"

    def end_access(self) -> None:
        self.active = False

    def secrets(self) -> list[str]:
        numbers = range(1, self.generation + 1)
        return [self._token(n) for n in numbers] + [f"SIMULATEDKEY{self.tag}{n}" for n in numbers]


class Trello(Service):
    key = "trello"
    docs = (
        f"{_GUIDES}/authorization/",
        f"{_GUIDES}/api-introduction/",
        f"{_GUIDES}/nested-resources/",
        f"{_GUIDES}/object-definitions/",
        f"{_GUIDES}/rate-limits/",
        f"{_REST}/api-group-boards/",
        f"{_REST}/api-group-cards/",
        f"{_REST}/api-group-members/",
        f"{_REST}/api-group-organizations/",
        "https://community.developer.atlassian.com/t/update-authenticated-access-to-s3/43681",
    )
    pages = 4
    main_route = "cards"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "access_lost": Arrives.next,
        # Trello names no removed cards: every second run is a full pass that finds them.
        "move": Arrives.second,
        "delete": Arrives.second,
    }
    unsupported = {
        "refresh": "a Trello token does not expire and has no refresh",
        "short_limit": "Trello answers 429 without a time; the connector waits its 10 s window",
        "rate_limit": "Trello answers 429 without a time; the connector waits its 10 s window",
        "endless_pages": "Trello lists the cards of a board without paging tokens",
        "empty_page": "Trello lists the cards of a board without paging tokens",
    }

    def __init__(self, name: str) -> None:
        self.api_hosts = frozenset({"api.trello.com"})
        self.sign_in = SignIn(
            docs=(f"{_GUIDES}/authorization/",),
            authorize_url="",
            token_url="",
            scopes=(),
            refresh_extra=None,
        )
        super().__init__(name)
        self.auth: ApiToken = ApiToken(name, self.sign_in)
        # What the credential holds after connecting.
        self.sign_in.keeps["service_account_json"] = self.key_fields()  # type: ignore[assignment]

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        return {"api_key": self.auth.key, "api_token": wrong or self.auth.access}

    # -- the sign-in -------------------------------------------------------------------

    def knows(self, call: Call) -> bool:
        return f"-token-{self.name}-" in call.headers.get("authorization", "")

    def is_signed_in(self, call: Call) -> bool:
        expected = f'OAuth oauth_consumer_key="{self.auth.key}", oauth_token="{self.auth.access}"'
        return self.auth.active and call.headers.get("authorization") == expected

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        check(call.method == "GET", "the connector only reads")
        check(not {"key", "token"} & set(call.query), "the sign-in belongs in the header")

    def unauthorized(self) -> Answer:
        return Answer(401, text="invalid token")

    def rate_limited(self, seconds: int) -> Answer:
        return Answer(
            429, json={"error": "API_TOKEN_LIMIT_EXCEEDED", "message": "Rate limit exceeded"}
        )

    # -- the Workspace -------------------------------------------------------------------

    def seed(self) -> None:
        self.count = 0
        self.boards: dict[str, dict[str, Any]] = {}
        self.lists: dict[str, dict[str, Any]] = {}
        self.cards: dict[str, dict[str, Any]] = {}
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.bytes: dict[str, bytes] = {}
        self.workspace = [
            self._membership(ADMIN, "admin"),
            self._membership(VERA, "normal"),
            self._membership(GONE, "normal", deactivated=True),
            self._membership(INVITED, "normal", unconfirmed=True),
        ]
        # Tim is a guest of the board, Lea an observer: members of the board, not of all.
        self._board(ROADMAP, "Roadmap", "org", [(TIM, "normal"), (LEA, "observer")])
        self._board(DEALS, "Deals", "private", [(ADMIN, "admin"), (LEA, "normal")])
        self._board(HANDBOOK, "Handbook", "public", [(ADMIN, "admin")])
        self._board(SECRET, "Secret", "private", [(ADMIN, "admin")])
        self.settings = {"board_ids": [ROADMAP, DEALS, HANDBOOK]}
        self.first = self._card(DEALS, self.own("Offer"), self.own("Ten percent"))
        self.second = self._card(ROADMAP, self.own("Launch plan"), self.own("In May"))
        self.third = self._card(ROADMAP, self.own("Budget"), self.own("Same as last year"))
        self._card(ROADMAP, self.own("Hiring"), self.own("Two people"))
        self.fourth = self._card(HANDBOOK, self.own("Holidays"), self.own("30 days"))
        self.cards[self.second]["checklists"] = [
            {
                "id": self._new_id(),
                "name": "Steps",
                "pos": 1,
                "checkItems": [
                    {"id": self._new_id(), "name": "Book the room", "pos": 1, "state": "complete"}
                ],
            }
        ]
        self._comment(self.second, "Please check the date")
        self._file(self.second, "Notes.txt", self.own("minutes of the meeting").encode())
        self._file(self.second, "Sketch.png", b"an image", expected=False)
        self._file(self.second, "Link.txt", b"elsewhere", expected=False, isUpload=False)
        archived = self._card(ROADMAP, "Old", "archived card")
        self.cards[archived]["closed"] = True
        dusty = self._list(ROADMAP, "Dusty", closed=True)
        self.cards[self._card(ROADMAP, "Older", "in an archived list")]["idList"] = dusty
        self._card(SECRET, "Secret", "not chosen")
        self.expect()

    def _new_id(self) -> str:
        self.count += 1
        return f"{int(self.early().timestamp()):08x}{self.count:016x}"

    def _membership(self, member: str, kind: str, **flags: bool) -> dict[str, Any]:
        return {
            "id": f"{int(member, 16) + 500:024x}",
            "idMember": member,
            "memberType": kind,
            "unconfirmed": False,
            "deactivated": False,
            **flags,
        }

    def _board(self, board_id: str, name: str, level: str, members: list[tuple[str, str]]) -> None:
        self.boards[board_id] = {
            "id": board_id,
            "name": self.own(name),
            "closed": False,
            "idOrganization": WORKSPACE,
            "prefs": {"permissionLevel": level},
            "url": f"https://trello.com/b/{board_id[-6:]}",
            "members": [self._membership(member, kind) for member, kind in members],
        }
        self._list(board_id, "To do")

    def _list(self, board_id: str, name: str, *, closed: bool = False) -> str:
        list_id = f"{len(self.lists) + 900:024x}"
        self.lists[list_id] = {"id": list_id, "name": name, "closed": closed, "idBoard": board_id}
        return list_id

    def _card(self, board_id: str, name: str, desc: str) -> str:
        card_id = self._new_id()
        list_id = next(k for k, v in self.lists.items() if v["idBoard"] == board_id)
        self.cards[card_id] = {
            "id": card_id,
            "name": name,
            "desc": desc,
            "closed": False,
            "idBoard": board_id,
            "idList": list_id,
            "url": f"https://trello.com/c/{card_id[-8:]}",
            "dateLastActivity": millis(self.early()),
            "due": None,
            "labels": [{"id": "c" * 24, "name": "Urgent", "color": "red"}],
            "checklists": [],
        }
        return card_id

    def _comment(self, card_id: str, text: str, author: str | None = "Vera") -> None:
        action = {
            "id": self._new_id(),
            "type": "commentCard",
            "date": millis(self.early()),
            "data": {"text": self.own(text), "idCard": card_id},
        }
        if author:
            action["memberCreator"] = {"id": VERA, "fullName": author}
        self.comments.setdefault(card_id, []).append(action)

    def _file(
        self, card_id: str, name: str, content: bytes, *, expected: bool = True, **fields: Any
    ) -> str:
        file_id = self._new_id()
        self.files[file_id] = {
            "id": file_id,
            "name": name,
            "fileName": name,
            "bytes": len(content),
            "isUpload": True,
            "date": millis(self.early()),
            "pos": self.count,
            "url": f"https://trello.com/1/cards/{card_id}/attachments/{file_id}/download/{name}",
            "card": card_id,
            "expected": expected,
            **fields,
        }
        self.bytes[file_id] = content
        return file_id

    def _readers(self, board: dict[str, Any]) -> frozenset[str] | str:
        level = board["prefs"]["permissionLevel"]
        if level == "public":
            return PUBLIC

        def inside(rows: list[dict[str, Any]]) -> set[str]:
            return {r["idMember"] for r in rows if not r["deactivated"] and not r["unconfirmed"]}

        readers = inside(board["members"])
        if level == "org":
            readers |= inside(self.workspace)
        return frozenset(readers)

    def expect(self) -> None:
        """What Rudix must hold: the open cards of the chosen boards and their files."""
        self.expected = {}
        for card_id, card in self.cards.items():
            board_id = card["idBoard"]
            if card["closed"] or board_id not in self.settings["board_ids"]:
                continue
            if self.lists[card["idList"]]["closed"]:
                continue
            readers = self._readers(self.boards[board_id])
            text = (card["name"].strip(), self.boards[board_id]["name"], card.get("desc") or "")
            text += tuple(c["data"]["text"] for c in self.comments.get(card_id, []))
            self.expected[f"card:{card_id}"] = Expect(card["name"].strip(), readers, text=text)
            for file_id, row in self.files.items():
                if row["card"] == card_id and row["expected"]:
                    content = None if row.get("broken") else self.bytes[file_id]
                    self.expected[f"attachment:{card_id}:{file_id}"] = Expect(
                        row["name"], readers, content=content
                    )

    # -- changes -----------------------------------------------------------------------

    def _touch(self, card_id: str) -> None:
        self.cards[card_id]["dateLastActivity"] = millis(self.tick())

    def add_item(self, title: str, text: str) -> str:
        card_id = self._card(ROADMAP, title, text)
        self.expect()
        return f"card:{card_id}"

    def edit(self) -> None:
        self.cards[self.first]["desc"] = self.own("Twelve percent from now on")
        self._touch(self.first)
        self.expect()

    def rename(self) -> None:
        self.cards[self.second]["name"] = self.own("Launch in June")
        self._touch(self.second)
        self.expect()

    def move(self) -> None:
        """One card to a board that is not chosen, one into an archived list."""
        self.cards[self.third]["idBoard"] = SECRET
        self.cards[self.third]["idList"] = next(
            k for k, v in self.lists.items() if v["idBoard"] == SECRET
        )
        self.cards[self.fourth]["idList"] = self._list(HANDBOOK, "Shelf", closed=True)
        self.expect()

    def delete(self) -> None:
        del self.cards[self.third]
        self.cards[self.fourth]["closed"] = True
        self.expect()

    def access_lost(self) -> None:
        self.boards[DEALS]["members"] = [
            row for row in self.boards[DEALS]["members"] if row["idMember"] != LEA
        ]
        self.workspace = [row for row in self.workspace if row["idMember"] != VERA]
        self.expect()

    def restricts(self) -> str:
        return f"card:{self.first}"

    def restrict(self) -> str:
        secret = self.own("the secret margin")
        self.cards[self.first]["desc"] = secret
        self._touch(self.first)
        self.boards[DEALS]["members"] = [self._membership(ADMIN, "admin")]
        self.expect()
        return secret

    def add_sparse(self) -> None:
        card_id = self._card(ROADMAP, "Sparse", "")
        keep = ("id", "name", "idList", "idBoard")
        self.cards[card_id] = {k: v for k, v in self.cards[card_id].items() if k in keep}
        self.cards[card_id]["closed"] = False
        self.expect()

    def add_odd(self) -> None:
        self._file(self.second, "Huge.txt", b"small in truth", expected=False, bytes=10**12)
        self._file(self.second, "Empty.txt", b"", expected=False)
        self._file(self.second, "noextension", b"unknown", expected=False)
        self._file(self.second, "Broken.txt", b"cannot be read", broken=True)
        self._comment(self.second, "from somebody who left", author=None)
        self.expect()

    # -- API -----------------------------------------------------------------------------

    @staticmethod
    def _only(row: dict[str, Any], fields: str) -> dict[str, Any]:
        return {k: v for k, v in row.items() if k == "id" or k in fields.split(",")}

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, text="The requested resource was not found.")

    @route("GET", "/1/members/me", query=("fields",))
    def _me(self, call: Call) -> Answer:
        return Answer(200, json={"id": ADMIN})

    @route(
        "GET",
        "/1/members/me/boards",
        query=("filter", "fields"),
        optional=("organization", "organization_fields"),
    )
    def _my_boards(self, call: Call) -> Answer:
        where = {"id": WORKSPACE, "displayName": self.own("Company")}
        rows = [
            {**self._only(board, call.query["fields"]), "organization": where}
            for board in self.boards.values()
            if not board["closed"]
        ]
        return Answer(200, json=rows)

    @route("GET", "/1/boards/{board}", query=("fields",))
    def _board_row(self, call: Call, board: str) -> Answer:
        if board not in self.boards:
            return self._missing()
        return Answer(200, json=self._only(self.boards[board], call.query["fields"]))

    @route("GET", "/1/boards/{board}/memberships", optional=("filter",))
    def _board_members(self, call: Call, board: str) -> Answer:
        return Answer(200, json=self.boards[board]["members"])

    @route("GET", "/1/organizations/{workspace}/memberships", optional=("filter",))
    def _workspace_members(self, call: Call, workspace: str) -> Answer:
        if workspace != WORKSPACE:
            return self._missing()
        return Answer(200, json=self.workspace)

    @route("GET", "/1/boards/{board}/lists", optional=("filter", "fields"))
    def _lists(self, call: Call, board: str) -> Answer:
        check(call.query.get("filter", "open") in ("all", "closed", "none", "open"), "filter")
        rows = [
            self._only(row, call.query.get("fields", "name,closed"))
            for row in self.lists.values()
            if row["idBoard"] == board and not row["closed"]
        ]
        return Answer(200, json=rows)

    @route(
        "GET",
        "/1/boards/{board}/cards",
        query=("filter", "fields", "limit"),
        optional=("before", "since", "sort"),
    )
    def cards(self, call: Call, board: str) -> Answer:
        check(call.query["filter"] == "open", "only open cards are asked for")
        limit = int(call.query["limit"])
        check(0 < limit <= 1000, "limit is at most 1000")
        before = call.query.get("before", "")
        rows = [
            self._only(card, call.query["fields"])
            for card_id, card in sorted(self.cards.items(), reverse=True)
            if card["idBoard"] == board and not card["closed"] and (not before or card_id < before)
        ][:limit]
        if self.paging.quirk == "repeated_item" and rows:
            self.paging.quirk_used = True
            rows = [rows[0], *rows]
        return Answer(200, json=rows)

    @route(
        "GET",
        "/1/cards/{card}",
        query=("fields",),
        optional=("checklists", "attachments", "attachment_fields"),
    )
    def _card_row(self, call: Call, card: str) -> Answer:
        if card not in self.cards:
            return self._missing()
        row = self.cards[card]
        answer = self._only(row, call.query["fields"])
        files = [f for f in self.files.values() if f["card"] == card]
        if "badges" in call.query["fields"].split(",") and "desc" in row:
            answer["badges"] = {"comments": len(self.comments.get(card, []))}
        if call.query.get("checklists") == "all" and "checklists" in row:
            answer["checklists"] = row["checklists"]
        if call.query.get("attachments") == "true":
            names = call.query.get("attachment_fields", "all")
            answer["attachments"] = [self._only(f, names) for f in files]
        return Answer(200, json=answer)

    @route("GET", "/1/cards/{card}/actions", query=("filter",), optional=("limit", "page"))
    def _actions(self, call: Call, card: str) -> Answer:
        check(0 < int(call.query.get("limit", "50")) <= 1000, "limit is at most 1000")
        kinds = call.query["filter"].split(",")
        rows = [a for a in self.comments.get(card, []) if a["type"] in kinds]
        return Answer(200, json=list(reversed(rows)))

    @route("GET", "/1/cards/{card}/attachments/{file}")
    def _attachment(self, call: Call, card: str, file: str) -> Answer:
        row = self.files.get(file)
        if row is None or row["card"] != card:
            return self._missing()
        hidden = ("card", "expected", "broken")
        return Answer(200, json={k: v for k, v in row.items() if k not in hidden})

    @route("GET", "/1/cards/{card}/attachments/{file}/download/{name}")
    def _bytes(self, call: Call, card: str, file: str, name: str) -> Answer:
        row = self.files.get(file)
        if row is None or row["card"] != card or row.get("broken"):
            return self._missing()
        check(name == row["fileName"] or name == quote(row["fileName"]), "the file name differs")
        return Answer(200, content=self.bytes[file])


SIMULATION = Trello
