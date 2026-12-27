"""A Zoom account with cloud recordings, seen by one of its users."""
# ruff: noqa: RUF012

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from urllib.parse import unquote

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_API = "https://developers.zoom.us/docs/api"
_HOST = "host-0ctZtY0REqWalTmwvrdIw"
_GRANTED = (
    "user:read:user",
    "cloud_recording:read:list_user_recordings",
    "cloud_recording:read:list_recording_files",
)


class Zoom(Service):
    key = "zoom"
    docs = (
        f"{_API}/meetings/#tag/cloud-recording/get/users/{{userId}}/recordings",
        f"{_API}/meetings/#tag/cloud-recording/get/meetings/{{meetingId}}/recordings",
        f"{_API}/users/#tag/users/get/users/{{userId}}",
        f"{_API}/using-zoom-apis/",
        f"{_API}/pagination/",
        f"{_API}/rate-limits/",
        f"{_API}/errors/",
    )
    sign_in = SignIn(
        docs=(
            "https://developers.zoom.us/docs/integrations/oauth/",
            "https://developers.zoom.us/docs/integrations/oauth-scopes-overview/",
        ),
        authorize_url="https://zoom.us/oauth/authorize",
        token_url="https://zoom.us/oauth/token",
        scopes=_GRANTED,
        client_auth="basic",
        rotates=True,
        # Only access tokens are documented here.
        revoke=Revoke(
            "POST",
            "https://zoom.us/oauth/revoke",
            "basic_form",
            gives_back=("access",),
            answer={"status": "success"},
        ),
        answer=lambda: {"scope": " ".join(_GRANTED), "api_url": "https://api.zoom.us"},
    )
    # Downloads need the token too, also after the redirect to another host of Zoom.
    api_hosts = frozenset({"api.zoom.us", "acme.zoom.us", "files.zoom.us"})
    pages = 6
    main_route = "recordings"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {
        "move": "a Zoom recording is in no folder; it belongs to the host of its meeting",
    }

    def seed(self) -> None:
        self.me: dict[str, Any] = {
            "id": _HOST,
            "email": self.person("olga"),
            "display_name": "Olga",
            "type": 2,
            "status": "active",
            "verified": 1,
            "account_id": "Cx3wERazSgup7ZWRHQM8-w",
        }
        self.meetings: dict[str, dict[str, Any]] = {}
        self.words: dict[str, str] = {}
        self.refused: set[str] = set()
        self.handed: dict[str, str] = {}
        self.first = self._meeting("Planning", "We start in May", age=1)
        self.second = self._meeting("Review", "The review went well", age=2)
        # An id Zoom wants to have encoded twice.
        self._meeting("Retrospective", "More tests please", age=3, uuid="/ajXp112Qmuo//Kj48==")
        self._meeting("Kickoff", "Welcome to the project", age=200)
        self._meeting("Too old", "not in the history", age=500, expected=False)
        # Without a transcript, and one of the private notes that Zoom keeps with recordings.
        silent = self._meeting("No transcript", "never", age=1, expected=False)
        self.meetings[silent]["recording_files"].pop()
        notes = self._meeting("My notes", "private notes", age=1, expected=False)
        self.meetings[notes]["type"] = "96"

    # -- data ------------------------------------------------------------------------

    def _meeting(
        self, topic: str, words: str, *, age: int, uuid: str = "", expected: bool = True
    ) -> str:
        number = len(self.meetings) + 1
        uuid = uuid or f"BOKXuumlTAGXuq+{number}wr3bLyuQ=="
        title = self.own(topic) if expected and age else topic
        start = iso(self.now - timedelta(days=age))
        self.meetings[uuid] = {
            "uuid": uuid,
            "id": 6840331990 + number,
            "account_id": self.me["account_id"],
            "host_id": _HOST,
            "topic": title,
            "type": "8",
            "start_time": start,
            "duration": 20,
            "share_url": f"https://acme.zoom.us/rec/share/{number}",
            "recording_play_passcode": "simulated-passcode",
            "recording_count": 2,
            "recording_files": [
                self._file(f"video-{number}", "MP4", start, 10**9),
                self._file(f"text-{number}", "TRANSCRIPT", start, 0),
            ],
        }
        self._say(uuid, words)
        if expected:
            self.expected[uuid] = Expect(title, frozenset({self.me["email"]}), (title, words))
        return uuid

    @staticmethod
    def _file(file_id: str, kind: str, start: str, size: int) -> dict[str, Any]:
        return {
            "id": file_id,
            "file_type": kind,
            "file_extension": "VTT" if kind == "TRANSCRIPT" else kind,
            "file_size": size,
            "recording_start": start,
            "recording_end": start,
            "recording_type": "audio_transcript" if kind == "TRANSCRIPT" else "active_speaker",
            "status": "completed",
        }

    def _say(self, uuid: str, words: str) -> None:
        file = self.meetings[uuid]["recording_files"][-1]
        text = f"WEBVTT\r\n\r\n1\r\n00:00:01.000 --> 00:00:04.000\r\nOlga: {words}\r\n"
        self.words[file["id"]] = text
        file["file_size"] = len(text.encode())

    def add_item(self, title: str, text: str) -> str:
        return self._meeting(title, text, age=0)

    def edit(self) -> None:
        """The host corrects the transcript on the web."""
        words = self.own("We start in June, not in May")
        self._say(self.first, words)
        old = self.expected[self.first]
        self.expected[self.first] = Expect(old.title, old.readers, (words,))

    def rename(self) -> None:
        self.meetings[self.first]["topic"] = "Planning 2"
        old = self.expected[self.first]
        self.expected[self.first] = Expect("Planning 2", old.readers, ("Planning 2",))

    def delete(self) -> None:
        """One recording goes to the trash, of another one only the transcript."""
        del self.meetings[self.second], self.expected[self.second]
        self.meetings[self.first]["recording_files"].pop()
        del self.expected[self.first]

    def access_lost(self) -> None:
        """A recording was handed to another host: its readers are not known any more."""
        self.meetings[self.first]["host_id"] = "another-host"
        old = self.expected[self.first]
        self.expected[self.first] = Expect(old.title, "unknown", old.text)

    def add_sparse(self) -> None:
        uuid = self._meeting("", "almost nothing known", age=1, expected=False)
        meeting = self.meetings[uuid]
        for name in ("topic", "duration", "share_url", "type", "recording_count"):
            del meeting[name]
        for name in ("file_size", "recording_type", "status", "recording_end"):
            del meeting["recording_files"][-1][name]
        self.expected[uuid] = Expect(
            "Zoom meeting", frozenset({self.me["email"]}), ("almost nothing known",)
        )

    def add_odd(self) -> None:
        silent = self._meeting("Nobody spoke", "", age=1)
        self.words[self.meetings[silent]["recording_files"][-1]["id"]] = "WEBVTT\r\n\r\n"
        refused = self._meeting("Refused", "cannot be downloaded", age=1)
        self.refused.add(self.meetings[refused]["recording_files"][-1]["id"])
        page = self._meeting("A page", "html instead of text", age=1)
        self.words[self.meetings[page]["recording_files"][-1]["id"]] = "<html>Sign in</html>"
        for uuid in (silent, refused, page):
            old = self.expected[uuid]
            self.expected[uuid] = Expect(old.title, old.readers)

    # -- API ---------------------------------------------------------------------------

    def unauthorized(self) -> Answer:
        return Answer(401, json={"code": 124, "message": "Invalid access token."})

    def rate_limited(self, seconds: int) -> Answer:
        body = {"code": 429, "message": "You have reached the maximum per-second rate limit."}
        return Answer(429, headers={"retry-after": str(seconds)}, json=body)

    def _shown(self, uuid: str) -> dict[str, Any]:
        """Every answer has new download addresses."""
        files = []
        for file in self.meetings[uuid]["recording_files"]:
            ticket = f"ticket.{self.name}.{len(self.handed)}"
            self.handed[ticket] = file["id"]
            files.append({**file, "download_url": f"https://acme.zoom.us/rec/download/{ticket}"})
        return {**self.meetings[uuid], "recording_files": files}

    @route("GET", "/v2/users/me", host="api.zoom.us")
    def _user(self, call: Call) -> Answer:
        return Answer(200, json=self.me)

    @route(
        "GET",
        "/v2/users/me/recordings",
        host="api.zoom.us",
        query=("from", "to"),
        optional=(
            *("page_size", "next_page_token", "mc", "trash", "trash_type", "meeting_id"),
            *("zra_status", "recording_source_type"),
        ),
    )
    def _recordings(self, call: Call) -> Answer:
        first, last = call.query["from"], call.query["to"]
        check(
            timedelta(0) <= date.fromisoformat(last) - date.fromisoformat(first)
            and date.fromisoformat(last) - date.fromisoformat(first) <= timedelta(days=30),
            "the range is at most a month",
        )
        size = int(call.query.get("page_size", "30"))
        check(1 <= size <= 300, "page_size is at most 300")
        kind = call.query.get("recording_source_type")
        check(kind in (None, "cloud_recording_only", "my_notes_recording_only"), "unknown source")
        check(call.query.get("trash", "false") == "false", "the trash has no date range")
        rows = [
            uuid
            for uuid, meeting in self.meetings.items()
            if first <= meeting["start_time"][:10] <= last
            and (kind != "cloud_recording_only" or meeting.get("type") != "96")
        ]
        # The token belongs to the same parameters. The strange pages come with the newest ones.
        shown, following = self.paging.cut(
            f"{first}-{last}-{size}-{kind}",
            rows,
            limit=size,
            token=call.query.get("next_page_token"),
            main=len(rows) > 2,
        )
        body = {
            "from": first,
            "to": last,
            "page_size": size,
            "total_records": len(rows),
            "next_page_token": following or "",
            "meetings": [self._shown(uuid) for uuid in shown],
        }
        return Answer(200, json=body)

    @route(
        "GET",
        "/v2/meetings/{meeting:path}/recordings",
        host="api.zoom.us",
        optional=("include_fields", "ttl"),
    )
    def _meeting_recordings(self, call: Call, meeting: str) -> Answer:
        # ``Call`` has decoded the path once.
        raw = call.request.url.raw_path.decode()
        segment = raw.removeprefix("/v2/meetings/").removesuffix("/recordings")
        uuid = unquote(segment)
        if "%" in uuid:
            uuid = unquote(uuid)
            check(uuid.startswith("/") or "//" in uuid, "encoded twice without need")
        else:
            check(not uuid.startswith("/") and "//" not in uuid, "this id is encoded twice")
        check("/" not in segment, "the id is not encoded")
        if uuid not in self.meetings:
            return Answer(404, json={"code": 3301, "message": "There is no recording."})
        return Answer(200, json=self._shown(uuid))

    @route("GET", "/rec/download/{ticket}", host="acme.zoom.us")
    def _download(self, call: Call, ticket: str) -> Answer:
        check(ticket in self.handed, "a download address nobody handed out")
        if self.handed[ticket] in self.refused:
            return Answer(403, json={"code": 200, "message": "No permission."})
        check(self.handed[ticket].startswith("text-"), "a video is downloaded")
        return Answer(302, headers={"location": f"https://files.zoom.us/replay/{ticket}"})

    @route("GET", "/replay/{ticket}", host="files.zoom.us")
    def _replay(self, call: Call, ticket: str) -> Answer:
        check(ticket in self.handed, "a download address nobody handed out")
        return Answer(200, text=self.words[self.handed[ticket]])


SIMULATION = Zoom
