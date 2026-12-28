"""One Discourse forum, read with an administrator's read-only API key.

Written from the API documentation and the source of Discourse (routes, API key handling,
controllers and serializers). The host is an address in numbers: requests go to the checked
address of a host, and the simulated internet has no name service.
"""
# ruff: noqa: RUF012

from __future__ import annotations

from typing import Any

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import PUBLIC, Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_REPO = "https://github.com/discourse/discourse/blob/main/"
_PER_PAGE = 30
_CHUNK = 20
_EVERYONE, _STAFF = 0, 3
_TEAM, _SECRET = 41, 42
_OPEN, _CLOSED, _OTHER = 5, 6, 7


class AdminKey(SignInServer):
    """An API key: no browser, no refresh, nothing to give back."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.renew()

    def _key(self, number: int) -> str:
        return f"simulatedplaceholder{self.tag}{number}".ljust(64, "0")

    def renew(self) -> None:
        self.generation += 1
        self.access = self._key(self.generation)
        self.active = True

    def end_access(self) -> None:
        self.active = False

    def secrets(self) -> list[str]:
        return [self._key(number) for number in range(1, self.generation + 1)]


class Discourse(Service):
    key = "discourse"
    docs = (
        "https://docs.discourse.org/",
        "https://meta.discourse.org/t/create-and-configure-an-api-key/230124",
        f"{_REPO}config/routes.rb",
        f"{_REPO}lib/topic_view.rb",
        f"{_REPO}lib/topic_query.rb",
        f"{_REPO}app/serializers/post_serializer.rb",
        f"{_REPO}app/serializers/category_serializer.rb",
        f"{_REPO}app/controllers/groups_controller.rb",
        f"{_REPO}app/controllers/admin/users_controller.rb",
    )
    pages = 4  # two, one, one, and the end
    main_route = "latest"
    settings = {"category_ids": [str(_OPEN), str(_CLOSED)]}
    narrows = True
    arrives = {
        # The one edit of a post that moves a topic up in the lists: a wiki first post. Other
        # edits change nothing a list shows; every sync reads a share of the topics again.
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {"refresh": "an API key has no refresh"}

    def __init__(self, name: str) -> None:
        self.host = f"93.184.215.{10 + sum(name.encode()) % 200}"
        self.api_hosts = frozenset({self.host})
        self.sign_in = SignIn(
            docs=("https://meta.discourse.org/t/create-and-configure-an-api-key/230124",),
            authorize_url="",
            token_url="",
            scopes=(),
            refresh_extra=None,
        )
        super().__init__(name)
        self.paging.cap = self.page_size
        self.auth: AdminKey = AdminKey(name, self.sign_in)
        self.sign_in.keeps["service_account_json"] = self.key_fields()  # type: ignore[assignment]

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        return {
            "address": f"https://{self.host}",
            "api_username": "admin",
            "api_key": wrong.replace("-", "").ljust(64, "0") if wrong else self.auth.access,
        }

    # -- sign-in ---------------------------------------------------------------------------

    def knows(self, call: Call) -> bool:
        return call.host == self.host

    def is_signed_in(self, call: Call) -> bool:
        # A request without a key is a visitor's; one with a wrong key is refused.
        given = call.headers.get("api-key")
        return given is None or (self.auth.active and given == self.auth.access)

    def unauthorized(self) -> Answer:
        return Answer(403, json={"errors": ["invalid"], "error_type": "invalid_access"})

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        check(call.headers["host"] == self.host, "the name of the forum is missing")
        check("authorization" not in call.headers, "Discourse takes Api-Key, not Authorization")
        if "api-key" in call.headers:
            check(call.headers.get("api-username") == "admin", "the API username is missing")

    def rate_limited(self, seconds: int) -> Answer:
        return Answer(
            429,
            headers={
                "Retry-After": str(seconds),
                "Discourse-Rate-Limit-Error-Code": "admin_api_key_rate_limit",
            },
            json={"error_type": "rate_limit", "extras": {"wait_seconds": seconds}},
        )

    # -- data ------------------------------------------------------------------------------

    def seed(self) -> None:
        self.users = [
            self._user(1, "admin", admin=True),
            self._user(2, "vera", moderator=True),
            self._user(3, "olga"),
            self._user(4, "nina"),
        ]
        self.users.append({**self._user(5, "gone"), "suspended_at": iso(self.early())})
        self.users.append({**self._user(6, "pending"), "active": False})
        self.groups: dict[int, dict[str, Any]] = {
            _TEAM: {"name": "team", "members": [3, 4, 5]},
            _SECRET: {"name": "board", "members": [3]},
        }
        self.categories: dict[int, dict[str, Any]] = {
            _OPEN: self._category(_OPEN, "General", None),
            _CLOSED: self._category(_CLOSED, "Team", [(_TEAM, 1), (_STAFF, 3)]),
            _OTHER: self._category(_OTHER, "Elsewhere", [(_SECRET, 1)]),
        }
        self.topics: dict[int, dict[str, Any]] = {}
        self.broken: set[int] = set()
        # Topics the API user has muted: lists leave them out, their address still works.
        self.muted: set[int] = set()
        self.seeded = False
        self.first = self._topic(_OPEN, self.own("How to deploy"), self.own("Which command"))
        self.second = self._topic(_OPEN, self.own("Who holds the keys"), self.own("Asking"))
        self._topic(_OPEN, self.own("Old build"), self.own("It fails"))
        self.inside = self._topic(_CLOSED, self.own("Team plan"), self.own("Only for us"))
        del self.expected[self._topic(_OTHER, "Not chosen", "another category")]
        hidden = self._topic(_OPEN, "Unlisted", "not listed")
        self._raw(hidden)["visible"] = False
        del self.expected[hidden]
        self.seeded = True

    def _user(
        self, number: int, name: str, *, admin: bool = False, moderator: bool = False
    ) -> dict[str, Any]:
        return {
            "id": number,
            "username": name,
            "email": self.person(name),
            "active": True,
            "admin": admin,
            "moderator": moderator,
            "trust_level": 1,
            "staged": False,
        }

    def _category(
        self, number: int, name: str, permissions: list[tuple[int, int]] | None
    ) -> dict[str, Any]:
        rows = permissions or [(_EVERYONE, 1)]
        return {
            "id": number,
            "name": name,
            "slug": name.lower(),
            "read_restricted": permissions is not None,
            "group_permissions": [
                {"group_id": group, "permission_type": kind, "group_name": "x"}
                for group, kind in rows
            ],
        }

    def _readers(self, category: int) -> frozenset[str] | str:
        row = self.categories[category]
        if not row["read_restricted"]:
            return PUBLIC
        active = [u for u in self.users if u["active"] and "suspended_at" not in u]
        allowed: set[str] = set()
        for entry in row["group_permissions"]:
            group = entry["group_id"]
            for user in active:
                staff = user["admin"] or user["moderator"]
                if (group == _STAFF and staff) or user["id"] in self.groups.get(group, {}).get(
                    "members", []
                ):
                    allowed.add(user["email"])
        return frozenset(allowed)

    def _time(self) -> str:
        return iso(self.tick() if getattr(self, "seeded", False) else self.early())

    def _post(self, number: int, text: str, **more: Any) -> dict[str, Any]:
        return {
            "id": number,
            "post_number": number % 1000,
            "username": "vera",
            "name": "Vera",
            "cooked": f"<p>{text}</p>",
            "created_at": self._time(),
            "post_type": 1,
            "hidden": False,
            "deleted_at": None,
            "user_deleted": False,
            **more,
        }

    def _topic(self, category: int, title: str, text: str) -> str:
        number = 100 + len(self.topics)
        first = self._post(number * 1000 + 1, text)
        reply = self._post(number * 1000 + 2, self.own(f"Reply {number}"))
        now = self._time()
        self.topics[number] = {
            "id": number,
            "title": title,
            "slug": "a-topic",
            "category_id": category,
            "archetype": "regular",
            "visible": True,
            "closed": False,
            "archived": False,
            "deleted_at": None,
            "created_at": now,
            "bumped_at": now,
            "last_posted_at": now,
            "tags": ["ops"],
            "posts": [
                first,
                reply,
                self._post(number * 1000 + 3, "a whisper of the staff", post_type=4),
                self._post(number * 1000 + 4, "flagged and hidden", hidden=True),
                self._post(number * 1000 + 5, "withdrawn", user_deleted=True),
            ],
        }
        item_id = self._item(number)
        self.expected[item_id] = Expect(
            title, self._readers(category), (text, self.own(f"Reply {number}"), "Vera")
        )
        return item_id

    def _item(self, number: int) -> str:
        from app.domains.connectors.sdk.content_hash import hash_text

        return f"{hash_text(self.host)[:12]}:{number}"

    def _raw(self, item_id: str) -> dict[str, Any]:
        return self.topics[int(item_id.partition(":")[2])]

    def _again(self, item_id: str, *text: str, title: str = "") -> None:
        want = self.expected[item_id]
        topic = self._raw(item_id)
        self.expected[item_id] = Expect(
            title or want.title, self._readers(topic["category_id"]), (*want.text, *text)
        )

    def _bump(self, topic: dict[str, Any]) -> None:
        topic["bumped_at"] = self._time()

    def _reply(self, item_id: str, text: str) -> None:
        topic = self._raw(item_id)
        number = topic["id"] * 1000 + len(topic["posts"]) + 1
        topic["posts"].append(self._post(number, text))
        topic["last_posted_at"] = topic["bumped_at"] = self._time()

    def add_item(self, title: str, text: str) -> str:
        return self._topic(_OPEN, title, text)

    def edit(self) -> None:
        said = self.own("Use the green button")
        topic = self._raw(self.first)
        topic["posts"][0].update(cooked=f"<p>{said}</p>", wiki=True)
        self._bump(topic)
        want = self.expected[self.first]
        self.expected[self.first] = Expect(want.title, want.readers, (said,))

    def rename(self) -> None:
        self._raw(self.first)["title"] = self.own("Another name")
        self._again(self.first, self.own("Another name"), title=self.own("Another name"))

    def move(self) -> None:
        self._raw(self.first)["category_id"] = _CLOSED
        self._again(self.first)

    def delete(self) -> None:
        # Staff still open a deleted topic by its id; lists leave it out.
        self._raw(self.second)["deleted_at"] = self._time()
        del self.expected[self.second]

    def access_lost(self) -> None:
        """A person leaves a group that may read a category."""
        self.groups[_TEAM]["members"].remove(4)
        self._again(self.inside)

    def open_up(self) -> None:
        self.categories[_CLOSED]["group_permissions"].append(
            {"group_id": _SECRET, "permission_type": 3, "group_name": "x"}
        )
        self.groups[_SECRET]["members"] = [2, 3, 4]
        self._raw(self.first)["category_id"] = _CLOSED
        self._again(self.first)

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("the launch is moved to Friday")
        self.categories[_CLOSED]["group_permissions"] = [
            {"group_id": _STAFF, "permission_type": 1, "group_name": "staff"}
        ]
        self._reply(self.first, secret)
        for item_id in (self.first, self.inside):
            self._again(item_id, *((secret,) if item_id == self.first else ()))
        return secret

    def add_sparse(self) -> None:
        item_id = self._topic(_OPEN, "", self.own("bare"))
        number = int(item_id.partition(":")[2])
        topic = self.topics[number]
        for key in ("tags", "slug", "bumped_at", "last_posted_at", "created_at"):
            del topic[key]
        for post in topic["posts"]:
            for key in ("name", "username", "created_at"):
                del post[key]
        self.expected[item_id] = Expect(f"Topic {number}", PUBLIC, (self.own("bare"),))

    def add_odd(self) -> None:
        odd = self._raw(self._topic(_OPEN, self.own("Odd"), self.own("readable")))
        odd["posts"][0]["cooked"] += "<script>bad()</script></b><pre>  x = 1</pre>&nbsp;"
        # A long topic, whose later posts are asked for by id.
        long = self._topic(_OPEN, self.own("Long"), self.own("start"))
        for number in range(30):
            self._reply(long, self.own(f"part {number}"))
        self._again(long, self.own("part 29"))
        broken = self._topic(_OPEN, self.own("Broken"), "cannot be read")
        self.broken.add(int(broken.partition(":")[2]))
        del self.expected[broken]

    # -- API -------------------------------------------------------------------------------

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"errors": ["not found"], "error_type": "not_found"})

    def _signed(self, call: Call) -> bool:
        return "api-key" in call.headers

    @route("GET", "/session/current.json")
    def _current(self, call: Call) -> Answer:
        if not self._signed(call):
            return Answer(404)
        return Answer(200, json={"current_user": {"id": 1, "username": "admin", "admin": True}})

    @route("GET", "/site.json")
    def _site(self, call: Call) -> Answer:
        check(self._signed(call), "the list of categories is read with the key")
        rows = [
            {key: row[key] for key in ("id", "name", "slug", "read_restricted")}
            for row in self.categories.values()
        ]
        return Answer(200, json={"categories": rows})

    @route("GET", "/c/{number}/show.json")
    def _show(self, call: Call, number: str) -> Answer:
        row = self.categories.get(int(number))
        if row is None:
            return self._missing()
        if self._signed(call):
            return Answer(200, json={"category": row})
        if row["read_restricted"]:
            return Answer(403, json={"error_type": "invalid_access"})
        public = {key: value for key, value in row.items() if key != "group_permissions"}
        return Answer(200, json={"category": public})

    @route(
        "GET",
        "/latest.json",
        query=("category", "no_subcategories", "order", "ascending", "page", "per_page"),
        optional=("topic_ids",),
    )
    def _latest(self, call: Call) -> Answer:
        check(self._signed(call), "topics are listed with the key")
        query = call.query
        check(query["order"] == "created" and query["ascending"] == "true", "oldest first")
        check(query["no_subcategories"] == "true", "only the chosen category")
        check(1 <= int(query["per_page"]) <= 100, "per_page is 1 to 100")
        only = {int(value) for value in query.get("topic_ids", "").split(",") if value}
        rows = [
            {
                **{key: value for key, value in topic.items() if key != "posts"},
                "posts_count": sum(p["deleted_at"] is None for p in topic["posts"]),
                "highest_post_number": len(topic["posts"]),
            }
            for topic in self.topics.values()
            if topic["category_id"] == int(query["category"])
            and topic["deleted_at"] is None
            and topic["id"] not in self.muted
            and (not only or topic["id"] in only)
        ]
        size = min(int(query["per_page"]), _PER_PAGE, self.paging.cap)
        number = int(query["page"])
        shown = rows[number * size : (number + 1) * size]
        more = (number + 1) * size < len(rows)
        quirk = self.paging.quirk
        if quirk == "endless":
            self.paging.quirk_used = True
            shown, more = shown or rows[:size], True
        elif quirk == "empty_page" and not self.paging.quirk_used and rows:
            # An empty page with a next one; everything moves one page back.
            self.paging.quirk_used = True
            self.shift = 1
            shown, more = [], True
        elif quirk == "repeated_item" and not self.paging.quirk_used and len(rows) > size:
            self.paging.quirk_used = True
            shown = [shown[0], shown[0], *shown[1:]]
        elif getattr(self, "shift", 0) and number > 0:
            shown = rows[(number - 1) * size : number * size]
            more = number * size < len(rows)
        listing: dict[str, Any] = {"topics": shown, "per_page": size}
        if more:
            listing["more_topics_url"] = f"/latest?page={number + 1}"
        return Answer(200, json={"topic_list": listing})

    @route("GET", "/t/{number}.json")
    def _topic_view(self, call: Call, number: str) -> Answer:
        topic = self.topics.get(int(number))
        if topic is None:
            return self._missing()
        if topic["id"] in self.broken:
            return Answer(422, json={"errors": ["cannot be shown"]})
        view = {key: value for key, value in topic.items() if key != "posts"}
        stream = [post["id"] for post in topic["posts"]]
        view["post_stream"] = {"posts": topic["posts"][:_CHUNK], "stream": stream}
        return Answer(200, json=view)

    @route("GET", "/t/{number}/posts.json", query=("post_ids[]",))
    def _posts(self, call: Call, number: str) -> Answer:
        topic = self.topics[int(number)]
        wanted = {int(value) for value in call.query["post_ids[]"].split(",")}
        posts = [post for post in topic["posts"] if post["id"] in wanted]
        return Answer(200, json={"id": topic["id"], "post_stream": {"posts": posts}})

    @route("GET", "/admin/users/list/active.json", query=("show_emails", "order", "asc", "page"))
    def _users(self, call: Call) -> Answer:
        check(self._signed(call), "users are listed for administrators")
        size = min(100, self.paging.cap)
        start = (int(call.query["page"]) - 1) * size
        return Answer(200, json=self.users[start : start + size])

    @route("GET", "/groups/by-id/{number}.json")
    def _group(self, call: Call, number: str) -> Answer:
        group = self.groups.get(int(number))
        if group is None:
            return self._missing()
        return Answer(200, json={"group": {"id": int(number), "name": group["name"]}})

    @route("GET", "/groups/{name}/members.json", query=("limit", "offset"))
    def _members(self, call: Call, name: str) -> Answer:
        group = next(g for g in self.groups.values() if g["name"] == name)
        limit, offset = int(call.query["limit"]), int(call.query["offset"])
        check(1 <= limit <= 1000, "at most 1000 members a page")
        rows = [{"id": number, "username": "x"} for number in group["members"]]
        meta = {"total": len(rows), "limit": limit, "offset": offset}
        return Answer(200, json={"members": rows[offset : offset + limit], "meta": meta})


SIMULATION = Discourse
