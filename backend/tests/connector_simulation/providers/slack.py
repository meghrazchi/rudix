"""A Slack workspace."""
# ruff: noqa: RUF012

from __future__ import annotations

import html
from datetime import UTC, datetime
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import Arrives, Expect, Service
from tests.connector_simulation.wire import Answer, Call, check, route

_METHOD = "https://docs.slack.dev/reference/methods"
_PAGE = ("cursor", "limit")
_MAIN = "C0GENERAL"
_NO_TOKEN = "the connector asks for messages before the oldest one it has, without a paging token"
_ONLY_REPLIES = (*_PAGE, "inclusive", "include_all_metadata", "latest", "oldest")


class Slack(Service):
    key = "slack"
    docs = (
        *(
            f"{_METHOD}/{name}"
            for name in (
                *("auth.test", "auth.revoke", "conversations.history", "conversations.info"),
                *("conversations.list", "conversations.members", "conversations.replies"),
                *("files.info", "users.list"),
            )
        ),
        "https://docs.slack.dev/apis/web-api/rate-limits",
    )
    sign_in = SignIn(
        docs=(
            f"{_METHOD}/oauth.v2.access",
            "https://docs.slack.dev/authentication/installing-with-oauth",
        ),
        authorize_url="https://slack.com/oauth/v2/authorize",
        token_url="https://slack.com/api/oauth.v2.access",
        scopes=(
            "channels:read",
            "channels:history",
            "users:read",
            "users:read.email",
            "files:read",
        ),
        scope_separator=",",
        client_auth="basic",
        refresh_extra=None,
        expires_in=None,
        revoke=Revoke("POST", "https://slack.com/api/auth.revoke", "form", gives_back=("access",)),
        answer=lambda: {
            "ok": True,
            "token_type": "bot",
            "scope": "channels:read,channels:history,users:read,users:read.email,files:read",
            "team": {"id": "T0ACME", "name": "Acme"},
        },
        keeps={"team_id": "T0ACME"},
        errors_with_200=True,
    )
    api_hosts = frozenset({"slack.com", "files.slack.com"})
    settings = {"channel_ids": [_MAIN]}
    pages = 3
    main_route = "history"
    # What was read before a limit is stored first; only a second refusal makes a run wait.
    refusals = 2
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {
        "refresh": "a bot token does not expire; renewing tokens is a choice of the Slack app",
        "endless_pages": _NO_TOKEN,
        "empty_page": _NO_TOKEN,
        "repeated_item": _NO_TOKEN,
    }

    def seed(self) -> None:
        self.channel = "general"
        self.posts: list[dict[str, Any]] = []
        self.files: dict[str, dict[str, Any]] = {}
        self.bytes: dict[str, bytes] = {}
        # Olga and Vera work here, Gino is a guest of the channel, Bot is a program.
        self.guests = ["U0GINO"]
        self.first = self._post(self.own("How do we deploy?"))
        self._post(self.own("Run the script"), "U0OLGA", thread=self.first)
        self._post(self.own("and wait"), "U0VERA", thread=self.first)
        self.loose = self._post(self.own("Lunch at noon"), "U0OLGA")
        self._post(self.own("Beep"), "U0BOT", bot_id="B1")
        self.second = self._post(self.own("Parking is full"))
        self._attach(self.second, "Map.txt", self.own("turn left"))
        thread = self._post(self.own("Who has the key?"))
        self._post(self.own("Me"), "U0OLGA", thread=thread)
        self._expect()

    # -- data ------------------------------------------------------------------------

    def _post(
        self, text: str, user: str = "U0VERA", *, thread: str | None = None, **extra: Any
    ) -> str:
        moment = self.tick() if hasattr(self, "expected") and self.expected else self.early()
        ts = f"{int(moment.timestamp())}.{len(self.posts):06d}"
        # Slack escapes three characters in texts.
        shown = html.escape(text, quote=False)
        post = {"type": "message", "ts": ts, "user": user, "text": shown, **extra}
        self.posts.append({**post, **({"thread_ts": thread} if thread else {})})
        return ts

    def _find(self, ts: str) -> dict[str, Any]:
        return next(post for post in self.posts if post["ts"] == ts)

    def _attach(self, ts: str, name: str, text: str, **changes: Any) -> str:
        file_id = f"F0{len(self.files):04d}"
        self.bytes[file_id] = text.encode()
        address = f"https://files.slack.com/files-pri/T0ACME-{file_id}/download/file.txt"
        self.files[file_id] = {
            "id": file_id,
            "name": name,
            "mode": "hosted",
            "mimetype": "text/plain",
            "size": len(text.encode()),
            "is_external": False,
            "channels": [_MAIN],
            "url_private_download": address,
            **changes,
        }
        self._find(ts).setdefault("files", []).append(self.files[file_id])
        return file_id

    def _replies(self, ts: str) -> list[dict[str, Any]]:
        return [post for post in self.posts if post.get("thread_ts") == ts]

    def _expect(self) -> None:
        """Threads, days of loose messages, and files, as the connector should cut them."""
        readers = frozenset({self.person("olga"), self.person("vera")})
        readers |= {self.person("gino")} if self.guests else set()
        self.expected = {}
        days: dict[str, list[str]] = {}
        for post in self.posts:
            text = html.unescape(post["text"])
            for file in post.get("files", []):
                if 0 < file["size"] < 10**9 and file["mode"] == "hosted":
                    content = self.bytes.get(file["id"])
                    self.expected[f"file:{_MAIN}:{file['id']}"] = Expect(
                        file["name"], readers, content=content
                    )
            if post.get("thread_ts") or post.get("bot_id") or not text.strip():
                continue
            replies = [html.unescape(reply["text"]) for reply in self._replies(post["ts"])]
            if replies:
                opening = " ".join(text.split())
                opening = f"{opening[:77].rstrip()}..." if len(opening) > 80 else opening
                self.expected[f"thread:{_MAIN}:{post['ts']}"] = Expect(
                    f"#{self.channel}: {opening}", readers, (text, *replies)
                )
            else:
                day = datetime.fromtimestamp(float(post["ts"]), UTC).date().isoformat()
                days.setdefault(day, []).append(text)
        for day, texts in days.items():
            title = f"#{self.channel} on {day}"
            self.expected[f"day:{_MAIN}:{day}"] = Expect(title, readers, tuple(texts))

    def add_item(self, title: str, text: str) -> str:
        """A thread: what was asked, and the answer."""
        ts = self._post(title)
        self._post(text, "U0OLGA", thread=ts)
        self._expect()
        return f"thread:{_MAIN}:{ts}"

    def edit(self) -> None:
        reply = self._replies(self.first)[0]
        edited = {"user": "U0OLGA", "ts": f"{int(self.tick().timestamp())}.000000"}
        reply.update(text=self.own("Ask the robot"), edited=edited)
        self._expect()

    def rename(self) -> None:
        self.channel = "news"
        self._expect()

    def move(self) -> None:
        """A first answer turns a loose message into a thread."""
        self._post(self.own("Not today"), thread=self.loose)
        self._expect()

    def delete(self) -> None:
        self.posts = [
            post
            for post in self.posts
            if self.first not in (post["ts"], post.get("thread_ts")) and post["ts"] != self.second
        ]
        self._expect()

    def access_lost(self) -> None:
        self.guests = []
        self._expect()

    def add_sparse(self) -> None:
        self.posts.append(
            {
                "type": "message",
                "ts": f"{int(self.early().timestamp())}.000999",
                "user": "U0NOBODY",
                "text": self.own("from an unknown person"),
            }
        )
        self._expect()

    def add_odd(self) -> None:
        ts = self._post(self.own("Some files"))
        self._attach(ts, "Huge.txt", "small in truth", size=10**12)
        self._attach(ts, "Empty.txt", "")
        self._attach(ts, "Elsewhere.txt", "on another service", mode="external")
        del self.bytes[self._attach(ts, "Broken.txt", "cannot be downloaded")]
        self._post("", "U0OLGA")
        self._post("<@U0NOBODY> <!here> <broken", "U0BOT", bot_id="B1")
        self._expect()

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        body = {"ok": False, "error": "ratelimited"}
        return Answer(429, headers={"retry-after": str(seconds)}, json=body)

    def unauthorized(self) -> Answer:
        return self._failed("token_revoked")

    @staticmethod
    def _failed(error: str) -> Answer:
        return Answer(200, json={"ok": False, "error": error})

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        on_files = call.path.startswith("/files-pri/")
        check(call.host == ("files.slack.com" if on_files else "slack.com"), "the wrong host")

    def _page(self, call: Call, name: str, field: str, rows: list[Any], most: int) -> Answer:
        limit = int(call.query.get("limit", "100"))
        check(1 <= limit <= most, f"limit is at most {most}")
        shown, following = self.paging.cut(
            name, rows, limit=limit, token=call.query.get("cursor") or None
        )
        metadata = {"next_cursor": following or ""}
        return Answer(200, json={"ok": True, field: shown, "response_metadata": metadata})

    @route("GET", "/api/auth.test")
    def _who(self, call: Call) -> Answer:
        site = f"https://acme-{self.name}.slack.com/"
        return Answer(200, json={"ok": True, "team_id": "T0ACME", "url": site, "user_id": "U0APP"})

    @route("GET", "/api/users.list", optional=(*_PAGE, "include_locale", "team_id"))
    def _users(self, call: Call) -> Answer:
        def user(user_id: str, **changes: Any) -> dict[str, Any]:
            name = user_id[2:].lower()
            return {
                "id": user_id,
                "team_id": "T0ACME",
                "deleted": False,
                "is_bot": False,
                "is_restricted": False,
                "is_ultra_restricted": False,
                "is_email_confirmed": True,
                "profile": {"real_name": name.title(), "email": self.person(name)},
                **changes,
            }

        rows = [
            user("U0VERA"),
            user("U0OLGA"),
            user("U0GINO", is_restricted=True),
            user("U0LEFT", deleted=True),
            user("U0BOT", is_bot=True),
        ]
        return self._page(call, "users", "members", rows, 1000)

    def _shown_channel(self, channel_id: str, name: str) -> dict[str, Any]:
        kind = {"is_channel": True, "is_private": False, "is_im": False, "is_mpim": False}
        return {"id": channel_id, "name": name, **kind, "is_member": True, "is_archived": False}

    @route("GET", "/api/conversations.info", query=("channel",), optional=("include_num_members",))
    def _info(self, call: Call) -> Answer:
        if call.query["channel"] != _MAIN:
            return self._failed("channel_not_found")
        return Answer(200, json={"ok": True, "channel": self._shown_channel(_MAIN, self.channel)})

    @route(
        "GET", "/api/conversations.list", optional=(*_PAGE, "exclude_archived", "types", "team_id")
    )
    def _channels(self, call: Call) -> Answer:
        kinds = set(call.query.get("types", "public_channel").split(","))
        check(kinds <= {"public_channel"}, "the token may not see private channels")
        names = {_MAIN: self.channel, "C0RANDOM": "random", "C0THIRD": "third"}
        rows = [self._shown_channel(*entry) for entry in names.items()]
        return self._page(call, "channels", "channels", rows, 999)

    @route("GET", "/api/conversations.members", query=("channel",), optional=_PAGE)
    def _members(self, call: Call) -> Answer:
        check(call.query["channel"] == _MAIN, "a channel that was not chosen")
        return self._page(call, "members", "members", ["U0VERA", *self.guests], 999)

    @route(
        "GET",
        "/api/conversations.history",
        query=("channel",),
        optional=(*_ONLY_REPLIES,),
    )
    def _history(self, call: Call) -> Answer:
        ask = call.query
        check(ask["channel"] == _MAIN, "a channel that was not chosen")
        limit = int(ask.get("limit", "100"))
        check(1 <= limit <= 999, "limit is at most 999")
        check("cursor" not in ask, "the simulation hands out no history cursor")
        rows = []
        for post in reversed(sorted(self.posts, key=lambda post: str(post["ts"]))):
            if post.get("thread_ts") or not ask["oldest"] < post["ts"] < ask["latest"]:
                continue
            count = len(self._replies(post["ts"]))
            rows.append({**post, "thread_ts": post["ts"], "reply_count": count} if count else post)
        body = {"ok": True, "messages": rows[:limit], "has_more": len(rows) > limit}
        return Answer(200, json=body)

    @route("GET", "/api/conversations.replies", query=("channel", "ts"), optional=_ONLY_REPLIES)
    def _thread(self, call: Call) -> Answer:
        ts = call.query["ts"]
        parent = [post for post in self.posts if post["ts"] == ts]
        if not parent:
            return self._failed("thread_not_found")
        rows = [{**post, "thread_ts": ts} for post in (*parent, *self._replies(ts))]
        return self._page(call, f"thread {ts}", "messages", rows, 1000)

    @route("GET", "/api/files.info", query=("file",), optional=(*_PAGE, "count", "page"))
    def _file(self, call: Call) -> Answer:
        if call.query["file"] not in self.bytes:
            return self._failed("file_not_found")
        return Answer(200, json={"ok": True, "file": self.files[call.query["file"]]})

    @route("GET", "/files-pri/{name}/download/file.txt", host="files.slack.com")
    def _download(self, call: Call, name: str) -> Answer:
        content = self.bytes[name.removeprefix("T0ACME-")]
        return Answer(200, content=content, headers={"content-type": "text/plain"})


SIMULATION = Slack
