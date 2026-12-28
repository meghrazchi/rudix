"""Two standard channels and a private one of a Microsoft Teams team."""
# ruff: noqa: RUF012

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from tests.connector_simulation.graph import (
    GRAPH,
    GRAPH_DOCS,
    graph_error,
    microsoft_sign_in,
    stable_id,
    throttled,
)
from tests.connector_simulation.service import Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_VIEW = "?view=graph-rest-1.0"
_CHANNEL = "/v1.0/teams/{team}/channels/{channel}"
_MESSAGES = f"{_CHANNEL}/messages"
_GENERAL, _HELP, _BOARD = (f"19:{name}@thread.tacv2" for name in ("general", "help", "board"))
# Replies that come with a post; the others are behind a link of their own.
_EXPANDED = 2


class MicrosoftTeams(Service):
    key = "microsoft-teams"
    docs = (
        f"{GRAPH_DOCS}/api/channel-list-messages{_VIEW}",
        f"{GRAPH_DOCS}/api/chatmessage-list-replies{_VIEW}",
        f"{GRAPH_DOCS}/api/chatmessage-delta{_VIEW}",
        f"{GRAPH_DOCS}/api/team-list-members{_VIEW}",
        f"{GRAPH_DOCS}/api/organization-list{_VIEW}",
        f"{GRAPH_DOCS}/api/user-list-joinedteams{_VIEW}",
        f"{GRAPH_DOCS}/api/channel-list{_VIEW}",
        f"{GRAPH_DOCS}/throttling",
    )
    sign_in = microsoft_sign_in(
        "organizations",
        (
            "offline_access",
            "User.Read",
            "Team.ReadBasic.All",
            "Channel.ReadBasic.All",
            "ChannelMessage.Read.All",
            "TeamMember.Read.All",
        ),
        prompt="select_account",
    )
    api_hosts = frozenset({"graph.microsoft.com"})
    pages = 6
    main_route = "messages"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        # A post has no name; its first line is the title in Rudix.
        "rename": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {"move": "a post cannot be moved to another channel"}

    def seed(self) -> None:
        self.team = stable_id(self.name, "team")
        self.channels = {_GENERAL: "standard", _HELP: "standard", _BOARD: "private"}
        self.settings = {"channel_ids": [f"{self.team}/{name}" for name in (_GENERAL, _HELP)]}
        self.members = ["olga", "vera", "gustav"]
        self.posts: dict[str, dict[str, Any]] = {}
        self.replies: dict[str, list[dict[str, Any]]] = {}
        # Posts in the order they changed; a change token is a place in it.
        self.journal: list[tuple[str, str]] = []
        self.marks: dict[str, int] = {}
        self.rounds: dict[str, tuple[str, dict[str, Any]]] = {}
        self.seeded = False
        self.first = self._post(_GENERAL, "Summer party", "On Friday at six")
        self._reply(self.first, "I bring cake", "vera")
        self.second = self._post(_GENERAL, "Office keys", "Who has them?")
        for number in range(_EXPANDED + 1):
            self._reply(self.second, f"not me {number}", "vera")
        self._post(_GENERAL, "New printer", "It is on floor two")
        self._post(_HELP, "Password", "Ask the desk")
        self._post(_BOARD, "Secret plan", "never sent")
        event = self._message("", "<systemEventMessage/>", "olga")
        event.update(messageType="systemEventMessage", channel=_GENERAL)
        event["from"] = None
        self.posts[event["id"]] = event
        self.seeded = True

    # -- data ------------------------------------------------------------------------

    def _message(self, subject: str, text: str, author: str) -> dict[str, Any]:
        moment = self.tick() if self.seeded else self.early()
        user = {"id": stable_id(self.name, author), "displayName": author.title()}
        return {
            "id": str(int(moment.timestamp() * 1000)),
            "replyToId": None,
            "messageType": "message",
            "createdDateTime": millis(moment),
            "lastModifiedDateTime": millis(moment),
            "deletedDateTime": None,
            "subject": subject or None,
            "policyViolation": None,
            "from": {"application": None, "device": None, "user": user},
            "body": {"contentType": "html", "content": f"<p>{text}</p>"},
            "attachments": [],
            "webUrl": None,
        }

    def _readers(self) -> frozenset[str]:
        """A guest's address is not proven by this tenant, so only the id is known."""
        return frozenset(
            stable_id(self.name, name) if name == "gustav" else self.person(name)
            for name in self.members
        )

    def _post(self, channel: str, subject: str, text: str, **values: Any) -> str:
        marked = self.own(subject) if subject else ""
        return self._raw_post(channel, marked, self.own(text), **values)

    def _raw_post(self, channel: str, subject: str, text: str, **values: Any) -> str:
        message = {**self._message(subject, text, "olga"), "channel": channel, **values}
        self.posts[message["id"]] = message
        self.replies[message["id"]] = []
        self.journal.append((channel, message["id"]))
        if channel != _BOARD:
            texts = (text, "Olga") if message["from"] else (text,)
            title = subject or text
            title = title if len(title) <= 120 else f"{title[:117].rstrip()}..."
            self.expected[self._item(message["id"])] = Expect(title, self._readers(), texts)
        return message["id"]

    def _item(self, post_id: str) -> str:
        return f"{self.team}/{self.posts[post_id]['channel']}/{post_id}"

    def _reply(self, post_id: str, text: str, author: str) -> None:
        reply = {**self._message("", self.own(text), author), "replyToId": post_id}
        self.replies[post_id].insert(0, reply)
        self._expect_text(post_id, self.own(text), author.title())

    def _expect_text(self, post_id: str, *texts: str) -> None:
        want = self.expected[self._item(post_id)]
        self.expected[self._item(post_id)] = Expect(
            want.title, want.readers, tuple(dict.fromkeys((*want.text, *texts)))
        )

    def _touch(self, post_id: str, **values: Any) -> None:
        self.posts[post_id].update(values, lastModifiedDateTime=millis(self.tick()))
        self.journal.append((self.posts[post_id]["channel"], post_id))

    def add_item(self, title: str, text: str) -> str:
        return self._item(self._raw_post(_GENERAL, title, text))

    def new(self) -> None:
        super().new()
        self._post(_HELP, "Broken mouse", "in room four")

    def edit(self) -> None:
        """A post is changed, and another one gets an answer."""
        text = self.own("On Saturday at six")
        self._touch(self.first, body={"contentType": "html", "content": f"<p>{text}</p>"})
        want = self.expected[self._item(self.first)]
        texts = tuple(old for old in want.text if "Friday" not in old)
        self.expected[self._item(self.first)] = Expect(want.title, want.readers, (*texts, text))
        self._reply(self.second, "Found them", "vera")

    def rename(self) -> None:
        self._touch(self.first, subject=self.own("Winter party"))
        want = self.expected[self._item(self.first)]
        self.expected[self._item(self.first)] = Expect(
            self.own("Winter party"), want.readers, want.text
        )

    def delete(self) -> None:
        """A deleted post stays in the lists without its text."""
        post_id = next(key for key, row in self.posts.items() if "Password" in str(row["subject"]))
        empty = {"contentType": "html", "content": ""}
        del self.expected[self._item(post_id)]
        self._touch(post_id, deletedDateTime=millis(self.tick()), body=empty, subject=None)

    def access_lost(self) -> None:
        self.members.remove("vera")
        for item_id, want in self.expected.items():
            self.expected[item_id] = Expect(want.title, self._readers(), want.text)

    def add_sparse(self) -> None:
        self._post(_GENERAL, "", "no subject and no author", **{"from": None})

    def add_odd(self) -> None:
        post_id = self._post(_GENERAL, "", "readable")
        content = f"<p>{self.own('readable')}<script>bad()</script></b><table><tr><td>&nbsp;"
        self.posts[post_id]["body"]["content"] = content
        file = {"contentType": "reference", "name": "plan.pdf", "contentUrl": "https://a.test/p"}
        shared = self._post(_GENERAL, "", "", attachments=[file, {"contentType": "unknown"}])
        self.posts[shared]["body"] = None
        self.expected[self._item(shared)] = Expect(
            "File: plan.pdf (https://a.test/p)", self._readers(), ("plan.pdf",)
        )
        # Blocked by the customer's own rules: it must not get into Rudix.
        blocked = self._post(_GENERAL, "Card number", "blocked")
        self.posts[blocked]["policyViolation"] = {"dlpAction": "blockAccess"}
        del self.expected[self._item(blocked)]

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return throttled(seconds)

    def unauthorized(self) -> Answer:
        return graph_error(401, "InvalidAuthenticationToken")

    def _channel(self, team: str, channel: str) -> dict[str, Any] | None:
        if team != self.team or channel not in self.channels:
            return None
        kind = self.channels[channel]
        return {"id": channel, "displayName": channel[3:].split("@")[0], "membershipType": kind}

    def _list(
        self, call: Call, rows: list[Any], *, default: int, most: int, main: bool = False
    ) -> tuple[list[Any], dict[str, str]]:
        """One page; the link to the next one holds the parameters of the first request."""
        token = call.query.get("$skiptoken")
        if token is None:
            asked = {name: value for name, value in call.query.items() if name != "$skiptoken"}
        else:
            check(set(call.query) == {"$skiptoken"}, "a next link is used as it is")
            check(token in self.rounds, "a paging token nobody handed out")
            asked = self.rounds[token][1]
        size = int(asked.get("$top", default))
        check(1 <= size <= most, f"$top is 1 to {most}")
        page, following = self.paging.cut(call.path, rows, limit=size, token=token, main=main)
        if following is None:
            return page, {}
        self.rounds[following] = (call.path, asked)
        link = f"{GRAPH}{self._encoded(call)}?$skiptoken={following}"
        return page, {"@odata.nextLink": link}

    @staticmethod
    def _encoded(call: Call) -> str:
        return call.request.url.raw_path.decode().split("?")[0]

    @staticmethod
    def _shown(message: dict[str, Any]) -> dict[str, Any]:
        return {name: value for name, value in message.items() if name != "channel"}

    @route("GET", "/v1.0/me/joinedTeams")
    def _teams(self, call: Call) -> Answer:
        teams = [{"id": self.team, "displayName": self.own("Team"), "isArchived": False}]
        return Answer(200, json={"value": teams})

    @route("GET", "/v1.0/teams/{team}/channels", optional=("$select", "$filter"))
    def _channels(self, call: Call, team: str) -> Answer:
        check(team == self.team, "a team of somebody else")
        return Answer(200, json={"value": [self._channel(team, name) for name in self.channels]})

    @route("GET", _CHANNEL, optional=("$select", "$filter"))
    def _one_channel(self, call: Call, team: str, channel: str) -> Answer:
        found = self._channel(team, channel)
        return Answer(200, json=found) if found else graph_error(404, "NotFound")

    @route("GET", "/v1.0/organization", optional=("$select",))
    def _organization(self, call: Call) -> Answer:
        domains = [{"name": f"{self.name}.example.test", "isDefault": True}]
        tenant = {"id": stable_id(self.name, "tenant"), "verifiedDomains": domains}
        return Answer(200, json={"value": [tenant]})

    @route(
        "GET", "/v1.0/teams/{team}/members", optional=("$filter", "$select", "$top", "$skiptoken")
    )
    def _team_members(self, call: Call, team: str) -> Answer:
        check(team == self.team, "a team of somebody else")
        rows = [
            {
                "userId": stable_id(self.name, name),
                "displayName": name.title(),
                "email": self.person(name),
                "tenantId": stable_id(self.name, "tenant"),
                "roles": ["guest"] if name == "gustav" else ["owner"] if name == "olga" else [],
            }
            for name in self.members
        ]
        page, link = self._list(call, rows, default=100, most=999)
        return Answer(200, json={"value": page, **link})

    @route("GET", _MESSAGES, optional=("$top", "$expand", "$skiptoken"))
    def _messages(self, call: Call, team: str, channel: str) -> Answer:
        if self._channel(team, channel) is None:
            return graph_error(404, "NotFound")
        rows = [row for row in self.posts.values() if row["channel"] == channel]
        # "Sorted by the last modified date of the entire reply chain."
        rows.sort(key=self._last_activity, reverse=True)
        page, link = self._list(call, rows, default=20, most=50, main=True)
        token = call.query.get("$skiptoken")
        asked = self.rounds[token][1] if token else call.query
        check(asked.get("$expand") in (None, "replies"), "only replies can be expanded")
        shown = [self._shown(row) for row in page]
        for row in shown if "$expand" in asked else ():
            replies = self.replies.get(row["id"], [])
            row["replies"] = replies[:_EXPANDED]
            if len(replies) > _EXPANDED:
                path = f"{self._encoded(call)}/{row['id']}/replies"
                plain = f"/v1.0/teams/{team}/channels/{channel}/messages/{row['id']}/replies"
                following = self.paging.cut(plain, replies, limit=_EXPANDED, token=None)[1]
                assert following is not None
                self.rounds[following] = (plain, {})
                row["replies@odata.nextLink"] = f"{GRAPH}{path}?$skiptoken={following}"
        return Answer(200, json={"@odata.count": len(shown), "value": shown, **link})

    def _last_activity(self, row: dict[str, Any]) -> str:
        chain = [row, *self.replies.get(row["id"], [])]
        return max(message["lastModifiedDateTime"] for message in chain)

    @route("GET", f"{_MESSAGES}/delta", optional=("$top", "$filter", "$skiptoken", "$deltatoken"))
    def _delta(self, call: Call, team: str, channel: str) -> Answer:
        """Changed posts. A new answer is not reported here, only its own post."""
        check(self._channel(team, channel) is not None, "an unknown channel")
        token = call.query.get("$deltatoken")
        if token is not None:
            check(token in self.marks, "a change token nobody handed out")
            changed = [key for name, key in self.journal[self.marks[token] :] if name == channel]
        else:
            changed = [key for key, row in self.posts.items() if row["channel"] == channel]
        rows = [self._shown(self.posts[key]) for key in dict.fromkeys(changed)]
        if "$filter" in call.query:
            match = re.fullmatch(r"lastModifiedDateTime gt (\S+)", call.query["$filter"])
            check(match is not None, "only 'lastModifiedDateTime gt' is supported")
            assert match is not None
            since = datetime.fromisoformat(match[1])
            rows = [r for r in rows if datetime.fromisoformat(r["lastModifiedDateTime"]) > since]
        page, link = self._list(call, rows, default=20, most=50)
        if not link:
            mark = f"mark.{self.name}.{len(self.marks) + 1}"
            self.marks[mark] = len(self.journal)
            link = {"@odata.deltaLink": f"{GRAPH}{self._encoded(call)}?$deltatoken={mark}"}
        return Answer(200, json={"value": page, **link})

    @route("GET", f"{_MESSAGES}/{{post}}")
    def _one_message(self, call: Call, team: str, channel: str, post: str) -> Answer:
        found = self.posts.get(post)
        if found is None or found["channel"] != channel or team != self.team:
            return graph_error(404, "NotFound")
        return Answer(200, json=self._shown(found))

    @route("GET", f"{_MESSAGES}/{{post}}/replies", optional=("$top", "$skiptoken"))
    def _some_replies(self, call: Call, team: str, channel: str, post: str) -> Answer:
        if post not in self.replies or team != self.team:
            return graph_error(404, "NotFound")
        page, link = self._list(call, self.replies[post], default=20, most=50)
        return Answer(200, json={"value": page, **link})


SIMULATION = MicrosoftTeams
