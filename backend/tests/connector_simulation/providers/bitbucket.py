"""A private Bitbucket Cloud repository with files and pull requests."""
# ruff: noqa: RUF012

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from tests.connector_simulation.oauth import SignIn
from tests.connector_simulation.service import Arrives, Expect, Service
from tests.connector_simulation.wire import Answer, Call, check, route

_REST = "https://developer.atlassian.com/cloud/bitbucket/rest"
_SUPPORT = "https://support.atlassian.com/bitbucket-cloud/docs"
_WORKSPACE = "11111111-1111-4111-8111-111111111111"
_REPOSITORY = "22222222-2222-4222-8222-222222222222"
_KEY = f"{_WORKSPACE}/{_REPOSITORY}"
_API = "/2.0/repositories/{workspace}/{repository}"
_PAGE = ("pagelen", "page")
_BRANCH = "release/1"
_QUERY = re.compile(
    r'state IN \("OPEN", "MERGED", "DECLINED", "SUPERSEDED"\) AND updated_on >= (\S+)'
)


def _micros(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.123456+00:00")


class Bitbucket(Service):
    key = "bitbucket"
    docs = (
        f"{_REST}/intro/",
        "https://api.bitbucket.org/swagger.json",
        f"{_REST}/api-group-repositories/",
        f"{_REST}/api-group-source/",
        f"{_REST}/api-group-refs/",
        f"{_REST}/api-group-commits/",
        f"{_REST}/api-group-pullrequests/",
        f"{_REST}/api-group-workspaces/",
        f"{_SUPPORT}/api-request-limits/",
    )
    sign_in = SignIn(
        docs=(
            f"{_SUPPORT}/use-oauth-on-bitbucket-cloud/",
            "https://community.developer.atlassian.com/t/"
            "oauth-2-0-and-api-authentication-changes-for-bitbucket-cloud/99003",
        ),
        authorize_url="https://bitbucket.org/site/oauth2/authorize",
        token_url="https://bitbucket.org/site/oauth2/access_token",
        scopes=("account", "repository", "pullrequest"),
        client_auth="basic",
        # "Using a refresh token issues a new refresh token."
        rotates=True,
        expires_in=3600,
        answer=lambda: {"scope": "pullrequest account repository"},
    )
    api_hosts = frozenset({"api.bitbucket.org"})
    pages = 5
    main_route = "source"
    narrows = True
    # The documentation of the limits names no header with a time to wait.
    long_wait = 900
    unsupported = {
        "short_limit": "Bitbucket does not say how long to wait, so the connector waits 15 minutes"
    }
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }

    def seed(self) -> None:
        # Bitbucket may send fewer entries than asked for.
        self.paging.cap = 2
        self.settings = {"repositories": [_KEY]}
        self.full_name = f"acme-{self.name}/handbook"
        self.private = True
        # Path to content per commit.
        self.commits: list[dict[str, bytes]] = []
        self.pulls: list[dict[str, Any]] = []
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.people = {201: "admin", 202: "write", 203: "read"}
        self._commit(
            {
                "README.md": self.own("Welcome").encode(),
                "docs/Guide.txt": self.own("Read this first").encode(),
                "docs/logo.png": b"an image",
                "docs/Old.md": self.own("Old rules").encode(),
            }
        )
        self.first = self._pull("Printer", self.own("It smokes"))
        self.second = self._pull("New door", self.own("It opens"))
        self._pull("Window", self.own("It is broken"))
        self._comment(2, self.own("Typo here"), inline={"path": "a.txt", "to": 3, "from": None})
        self._comment(2, self.own("Not sent yet"), pending=True)
        self._comment(2, "", deleted=True)
        self._expect_pull(2, self.own("It opens"), self.own("Typo here"))
        self.started = True

    # -- data ------------------------------------------------------------------------

    def _readers(self) -> frozenset[str] | str:
        return frozenset(self._person(number) for number in self.people)

    @staticmethod
    def _person(number: int) -> str:
        return f"00000000-0000-4000-8000-{number:012}"

    def _user(self, number: int) -> dict[str, Any]:
        return {
            "type": "user",
            "uuid": f"{{{self._person(number)}}}",
            "display_name": f"Person {number}",
            "nickname": f"person{number}",
        }

    def _time(self) -> str:
        return _micros(self.tick() if hasattr(self, "started") else self.early())

    def _commit(self, changes: dict[str, bytes | None]) -> None:
        files = dict(self.commits[-1]) if self.commits else {}
        for path, content in changes.items():
            item_id = f"file:{_KEY}:{path}"
            if content is None:
                del files[path]
                self.expected.pop(item_id, None)
                continue
            files[path] = content
            if path.endswith((".md", ".txt")):
                self.expected[item_id] = Expect(
                    f"handbook/{path}", self._readers(), content=content
                )
        self.commits.append(files)
        self._time()

    def _pull(self, title: str, text: str) -> str:
        number, now = len(self.pulls) + 1, self._time()
        self.pulls.append(
            {
                "type": "pullrequest",
                "id": number,
                "title": title,
                "summary": {"type": "rendered", "raw": text, "markup": "markdown", "html": ""},
                "state": "OPEN" if number % 2 else "MERGED",
                "author": self._user(201),
                "comment_count": 0,
                "created_on": now,
                "updated_on": now,
            }
        )
        self._expect_pull(number, text)
        return f"pull_request:{_KEY}#{number}"

    def _expect_pull(self, number: int, *text: str) -> None:
        title = f"{self.pulls[number - 1]['title'] or 'Untitled'} (#{number})"
        self.expected[f"pull_request:{_KEY}#{number}"] = Expect(title, self._readers(), text)

    def _comment(self, number: int, text: str, **extra: Any) -> None:
        now, comments = self._time(), self.comments.setdefault(number, [])
        comments.append(
            {
                "type": "pullrequest_comment",
                "id": 900 + len(comments),
                "content": {"type": "rendered", "raw": text, "markup": "markdown", "html": ""},
                "user": self._user(202),
                "created_on": now,
                "updated_on": now,
                "deleted": False,
                "pending": False,
                **extra,
            }
        )
        self.pulls[number - 1]["comment_count"] += 1

    def _change(self, number: int, text: str | None = None, **changes: Any) -> None:
        pull = self.pulls[number - 1]
        if text is not None:
            changes["summary"] = {**pull["summary"], "raw": text}
        pull.update(changes, updated_on=self._time())

    def add_item(self, title: str, text: str) -> str:
        return self._pull(title, text)

    def edit(self) -> None:
        self._change(1, self.own("It is on fire"))
        self._expect_pull(1, self.own("It is on fire"))
        self._commit({"README.md": self.own("Welcome back").encode()})

    def new(self) -> None:
        super().new()
        self._commit({"docs/new/Rules.md": self.own("New rules").encode()})

    def rename(self) -> None:
        self._change(1, title="Printer is gone")
        self._expect_pull(1, self.own("It smokes"))

    def move(self) -> None:
        """A file in another folder is another item."""
        content = self.commits[-1]["docs/Old.md"]
        self._commit({"docs/Old.md": None, "archive/Old.md": content})

    def delete(self) -> None:
        """Pull requests cannot be deleted."""
        self._commit({"docs/Guide.txt": None})

    def access_lost(self) -> None:
        del self.people[203]
        self._expect_readers()

    def _expect_readers(self) -> None:
        for item_id, want in self.expected.items():
            self.expected[item_id] = Expect(want.title, self._readers(), want.text, want.content)

    def open_up(self) -> None:
        self.private = False

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("Olga did it")
        self.private = True
        self._change(1, secret)
        self._expect_pull(1, secret)
        self._expect_readers()
        return secret

    def add_sparse(self) -> None:
        number = int(self._pull("", "").rpartition("#")[2])
        pull = self.pulls[number - 1]
        pull.update(title=None, summary=None, author=None)
        del pull["comment_count"]
        self._expect_pull(number, "Former user")

    def add_odd(self) -> None:
        """Files without usable text are no items."""
        odd = {
            "Huge.txt": b"x" * (3 * 1024 * 1024),
            "Empty.txt": b"",
            "Broken.txt": b"\xff\xfe\x00 not text",
        }
        self._commit(dict(odd))
        for name in odd:
            del self.expected[f"file:{_KEY}:{name}"]

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return Answer(
            429, headers={"X-RateLimit-Limit": "1000", "X-RateLimit-Resource": "api"}, text=""
        )

    @staticmethod
    def _error(status: int, message: str) -> Answer:
        return Answer(status, json={"type": "error", "error": {"message": message}})

    def unauthorized(self) -> Answer:
        return self._error(401, "Access token expired.")

    def _missing(self) -> Answer:
        return self._error(404, "Resource not found")

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        raw = str(call.request.url)
        check("{" not in raw and "}" not in raw, "braces are encoded in addresses")

    def _list(
        self, call: Call, listing: str, rows: list[Any], *, main: bool = False, most: int = 100
    ) -> Answer:
        size = int(call.query.get("pagelen", 10))
        check(10 <= size <= most, f"pagelen is 10 to {most}")
        shown, token = self.paging.cut(
            listing, rows, limit=size, token=call.query.get("page"), main=main
        )
        body: dict[str, Any] = {"values": shown, "pagelen": size}
        if token:
            path = call.request.url.raw_path.decode().split("?")[0]
            query = urlencode({**call.query, "page": token})
            body["next"] = f"https://api.bitbucket.org{path}?{query}"
        return Answer(200, json=body)

    @staticmethod
    def _is_ours(workspace: str, repository: str = f"{{{_REPOSITORY}}}") -> bool:
        return (workspace, repository) == (f"{{{_WORKSPACE}}}", f"{{{_REPOSITORY}}}")

    def _shown(self) -> dict[str, Any]:
        return {
            "type": "repository",
            "uuid": f"{{{_REPOSITORY}}}",
            "full_name": self.full_name,
            "name": "Handbook",
            "is_private": self.private,
            "scm": "git",
            "mainbranch": {"type": "branch", "name": _BRANCH},
        }

    @route("GET", _API)
    def _one_repository(self, call: Call, workspace: str, repository: str) -> Answer:
        if not self._is_ours(workspace, repository):
            return self._missing()
        return Answer(200, json=self._shown())

    @route(
        "GET",
        "/2.0/workspaces/{workspace}/permissions/repositories/{repository}",
        optional=(*_PAGE, "q", "sort"),
    )
    def _permissions(self, call: Call, workspace: str, repository: str) -> Answer:
        rows = [
            {"type": "repository_permission", "user": self._user(number), "permission": level}
            for number, level in self.people.items()
        ]
        return self._list(call, "permissions", rows)

    @staticmethod
    def _sha(number: int) -> str:
        return hashlib.sha1(b"commit %d" % number, usedforsecurity=False).hexdigest()

    def _files(self, commit: str) -> dict[str, bytes] | None:
        known = {self._sha(number): files for number, files in enumerate(self.commits)}
        return known.get(commit)

    @route("GET", f"{_API}/refs/branches", optional=(*_PAGE, "q", "sort"))
    def _branches(self, call: Call, workspace: str, repository: str) -> Answer:
        check(call.query.get("q") == f'name = "{_BRANCH}"', "an unknown branch filter")
        target = {
            "type": "commit",
            "hash": self._sha(len(self.commits) - 1),
            "date": _micros(self.now),
        }
        rows = [{"type": "branch", "name": _BRANCH, "target": target}]
        return self._list(call, "branches", rows)

    @route("GET", f"{_API}/commit/{{commit}}")
    def _one_commit(self, call: Call, workspace: str, repository: str, commit: str) -> Answer:
        if self._files(commit) is None:
            return self._missing()
        return Answer(200, json={"type": "commit", "hash": commit})

    @staticmethod
    def _entry(path: str, content: bytes | None) -> dict[str, Any]:
        if content is None:
            return {"type": "commit_directory", "path": path}
        attributes = ["binary"] if path.endswith(".png") else []
        return {
            "type": "commit_file",
            "path": path,
            "size": len(content),
            "attributes": attributes,
            "mimetype": None,
        }

    def _below(self, files: dict[str, bytes], folder: str, depth: int) -> list[dict[str, Any]]:
        """Breadth first, down to ``depth`` levels below the folder."""
        entries: dict[str, bytes | None] = {}
        for path, content in files.items():
            if not path.startswith(folder):
                continue
            parts = path.removeprefix(folder).split("/")
            for level in range(1, min(len(parts) - 1, depth) + 1):
                entries[folder + "/".join(parts[:level])] = None
            if len(parts) <= depth:
                entries[path] = content
        order = sorted(entries, key=lambda path: (path.count("/"), path))
        return [self._entry(path, entries[path]) for path in order]

    @route("GET", f"{_API}/src/{{commit}}/", optional=(*_PAGE, "max_depth", "q", "sort"))
    def _source(
        self, call: Call, workspace: str, repository: str, commit: str, folder: str = ""
    ) -> Answer:
        files = self._files(commit)
        if files is None:
            return self._missing()
        rows = self._below(files, folder, int(call.query.get("max_depth", 1)))
        return self._list(call, f"src {commit} {folder}", rows, main=True)

    @route(
        "GET",
        f"{_API}/src/{{commit}}/{{path:path}}",
        optional=(*_PAGE, "max_depth", "format", "q", "sort"),
    )
    def _file(self, call: Call, workspace: str, repository: str, commit: str, path: str) -> Answer:
        files = self._files(commit) or {}
        check(call.query.get("format", "meta") == "meta", "an unknown format")
        if path in files:
            if "format" in call.query:
                return Answer(200, json=self._entry(path, files[path]))
            return Answer(200, content=files[path])
        if any(name.startswith(f"{path}/") for name in files):
            if "format" in call.query:
                return Answer(200, json=self._entry(path, None))
            return self._source(call, workspace, repository, commit, f"{path}/")
        return self._missing()

    @route(
        "GET",
        f"{_API}/diffstat/{{spec}}",
        optional=(*_PAGE, "topic", "ignore_whitespace", "renames", "path"),
    )
    def _diffstat(self, call: Call, workspace: str, repository: str, spec: str) -> Answer:
        check(call.query.get("topic") == "false", "only a two-dot comparison shows everything")
        # "The first commit is the one with the changes", the reverse of git.
        new, old = (self._files(name) for name in spec.split(".."))
        if new is None or old is None:
            return self._missing()
        rows = []
        for path in sorted(new.keys() | old.keys()):
            if new.get(path) == old.get(path):
                continue
            sides = {
                name: {"type": "commit_file", "path": path} if path in files else None
                for name, files in (("old", old), ("new", new))
            }
            status = "modified" if all(sides.values()) else "added" if path in new else "removed"
            rows.append({"type": "diffstat", "status": status, **sides})
        return self._list(call, f"diff {spec}", rows, most=5000)

    @route("GET", f"{_API}/pullrequests", optional=(*_PAGE, "state", "q", "sort"))
    def _pull_requests(self, call: Call, workspace: str, repository: str) -> Answer:
        check(call.query.get("sort") == "updated_on", "an order without a rule")
        asked = _QUERY.fullmatch(call.query.get("q", ""))
        check(asked, "only open pull requests are listed without all states")
        assert asked is not None
        since = datetime.fromisoformat(asked[1])
        rows = [
            pull
            for pull in sorted(self.pulls, key=lambda p: (p["updated_on"], p["id"]))
            if datetime.fromisoformat(pull["updated_on"]) >= since
        ]
        return self._list(call, f"pulls {asked[1]}", rows, most=50)

    @route("GET", f"{_API}/pullrequests/{{number}}")
    def _one_pull_request(self, call: Call, workspace: str, repository: str, number: str) -> Answer:
        return Answer(200, json=self.pulls[int(number) - 1])

    @route(
        "GET", f"{_API}/pullrequests/{{number}}/comments", optional=(*_PAGE, "q", "sort", "fields")
    )
    def _said(self, call: Call, workspace: str, repository: str, number: str) -> Answer:
        return self._list(call, f"comments {number}", self.comments.get(int(number), []))

    @route("GET", "/2.0/user/workspaces", optional=(*_PAGE, "sort", "administrator"))
    def _workspaces(self, call: Call) -> Answer:
        workspace = {"type": "workspace_base", "uuid": f"{{{_WORKSPACE}}}", "slug": "acme"}
        rows = [{"type": "workspace_access", "administrator": True, "workspace": workspace}]
        return self._list(call, "workspaces", rows)

    @route("GET", "/2.0/repositories/{workspace}", optional=(*_PAGE, "role", "q", "sort"))
    def _repositories(self, call: Call, workspace: str) -> Answer:
        check(call.query.get("role") in ("admin", "contributor", "member", "owner"), "a role")
        return self._list(call, "repositories", [self._shown()] if self._is_ours(workspace) else [])


SIMULATION = Bitbucket
