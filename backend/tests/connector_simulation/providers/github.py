"""A GitHub organization with one private repository."""
# ruff: noqa: RUF012

from __future__ import annotations

import hashlib
import time
from datetime import datetime
from typing import Any

from tests.connector_simulation.oauth import CLIENT_ID, Revoke, SignIn
from tests.connector_simulation.service import PUBLIC, Arrives, Expect, Readers, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://docs.github.com/en"
_APP = f"{_DOCS}/apps/creating-github-apps/authenticating-with-a-github-app"
_PAGE = ("per_page", "page")
_JSON, _RAW = "application/vnd.github+json", "application/vnd.github.raw+json"
_NUMBERS = "pages are plain numbers that the connector counts itself"


class GitHub(Service):
    key = "github"
    docs = (
        "https://github.com/github/rest-api-description (api.github.com, 2022-11-28)",
        f"{_DOCS}/rest/using-the-rest-api/rate-limits-for-the-rest-api",
    )
    sign_in = SignIn(
        docs=(
            f"{_APP}/generating-a-user-access-token-for-a-github-app",
            f"{_APP}/refreshing-user-access-tokens",
        ),
        authorize_url="https://github.com/login/oauth/authorize",
        token_url="https://github.com/login/oauth/access_token",
        scopes=("offline_access",),
        pkce=True,
        rotates=True,
        expires_in=28800,
        revoke=Revoke(
            "DELETE",
            f"https://api.github.com/applications/{CLIENT_ID}/token",
            "basic_json",
            gives_back=("access",),
        ),
        answer=lambda: {"scope": "", "refresh_token_expires_in": 15897600},
        errors_with_200=True,
    )
    api_hosts = frozenset({"api.github.com"})
    pages = 5
    main_route = "issues"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        # A deleted file arrives at once; no list names a deleted issue.
        "delete": Arrives.full,
        "access_lost": Arrives.next,
    }
    unsupported = {
        "endless_pages": f"{_NUMBERS}; it stops after 1,000 without a newer issue",
        "empty_page": _NUMBERS,
    }

    def seed(self) -> None:
        self.owner = f"acme-{self.name}"
        self.repo = f"{self.owner}/Handbook"
        self.key_name = self.repo.lower()
        self.settings = {"repositories": [self.repo]}
        # Path to content per commit; blobs are named by their content.
        self.commits: list[dict[str, bytes]] = []
        self.blobs: dict[str, bytes] = {}
        self.issues: list[dict[str, Any]] = []
        self.comments: dict[tuple[str, int], list[dict[str, Any]]] = {}
        self.people = {200: "vera", 201: "olga"}
        self.private = True
        self.binary: set[str] = set()
        self._commit(
            {
                "README.md": self.own("Welcome").encode(),
                "docs/Guide.txt": self.own("Read this first").encode(),
                "docs/logo.png": b"an image",
                "docs/Old.md": self.own("Old rules").encode(),
            }
        )
        self.first = self._issue("Printer", self.own("It smokes"))
        self.second = self._issue("Door", self.own("It squeaks"), pull=True)
        self._say("issues", 2, "comments", self.own("I oil it"))
        self._say("pulls", 2, "reviews", self.own("Looks good"))
        self._say("pulls", 2, "comments", self.own("Typo here"))
        self._issue("Window", self.own("It is open"))
        texts = ("I oil it", "Looks good", "Typo here", "It squeaks")
        self._expect(self.second, "Door (#2)", *(self.own(text) for text in texts))

    # -- data ------------------------------------------------------------------------

    @property
    def _readers(self) -> Readers:
        if not self.private:
            return PUBLIC
        return frozenset(str(number) for number in self.people)

    def _expect(self, item_id: str, title: str, *text: str) -> None:
        self.expected[item_id] = Expect(title, self._readers, text)

    def _commit(self, changes: dict[str, bytes | None]) -> None:
        files = dict(self.commits[-1]) if self.commits else {}
        for path, content in changes.items():
            item_id = f"file:{self.key_name}:{path}"
            if content is None:
                del files[path]
                self.expected.pop(item_id, None)
                continue
            files[path] = content
            if path.endswith((".md", ".txt")):
                self.expected[item_id] = Expect(f"Handbook/{path}", self._readers, content=content)
        self.commits.append(files)

    def _time(self) -> str:
        return iso(self.tick() if hasattr(self, "first") else self.early())

    def _user(self, number: int) -> dict[str, Any]:
        return {"login": self.people.get(number, "ghost"), "id": number, "type": "User"}

    def _issue(self, title: str, text: str, *, pull: bool = False) -> str:
        number, now = len(self.issues) + 1, self._time()
        issue = {
            "id": 70_000 + number,
            "number": number,
            "title": title,
            "body": text,
            "state": "open",
            "user": self._user(200),
            "labels": [],
            "comments": 0,
            "created_at": now,
            "updated_at": now,
        }
        self.issues.append({**issue, **({"pull_request": {"merged_at": None}} if pull else {})})
        item_id = f"issue:{self.key_name}#{number}"
        self._expect(item_id, f"{title} (#{number})", text)
        return item_id

    def _say(self, collection: str, number: int, listing: str, text: str) -> None:
        now = self._time()
        entry = {"id": 80_000 + len(self.comments), "user": self._user(201), "body": text}
        entry |= {"submitted_at": now, "state": "COMMENTED"} if listing == "reviews" else {}
        entry |= {"path": "a.txt"} if collection == "pulls" else {}
        self.comments.setdefault((f"{collection}/{listing}", number), []).append(
            {**entry, "created_at": now}
        )
        if collection == "issues":
            self.issues[number - 1]["comments"] += 1

    def _change(self, number: int, **changes: Any) -> None:
        self.issues[number - 1].update(changes, updated_at=self._time())

    def add_item(self, title: str, text: str) -> str:
        return self._issue(title, text)

    def edit(self) -> None:
        self._change(1, body=self.own("It is on fire"))
        self._expect(self.first, "Printer (#1)", self.own("It is on fire"))
        self._commit({"README.md": self.own("Welcome back").encode()})

    def new(self) -> None:
        super().new()
        self._commit({"docs/New rules.md": self.own("New rules").encode()})

    def rename(self) -> None:
        self._change(1, title="Printer is gone")
        self._expect(self.first, "Printer is gone (#1)", self.own("It smokes"))

    def move(self) -> None:
        """A file in another folder is another item for GitHub."""
        content = self.commits[-1]["docs/Old.md"]
        self._commit({"docs/Old.md": None, "archive/Old.md": content})

    def delete(self) -> None:
        self._commit({"docs/Guide.txt": None})
        self.issues[1] = {}
        del self.expected[self.second]

    def access_lost(self) -> None:
        del self.people[201]
        self._expect_readers()

    def _expect_readers(self) -> None:
        for item_id, want in self.expected.items():
            self.expected[item_id] = Expect(want.title, self._readers, want.text, want.content)

    def open_up(self) -> None:
        self.private = False
        self._expect_readers()

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        """The repository is not public any more."""
        self.private = True
        self._expect_readers()
        secret = self.own("Olga did it")
        self._change(1, body=secret)
        self._expect(self.first, "Printer (#1)", secret)
        return secret

    def add_sparse(self) -> None:
        self._issue("", "")
        issue = self.issues[-1]
        issue.update(title=None, body=None, user=None)
        del issue["labels"]
        self._expect(
            f"issue:{self.key_name}#{issue['number']}", f"Untitled (#{issue['number']})", "ghost"
        )

    def add_odd(self) -> None:
        self._commit(
            {
                "Huge.txt": b"x" * (3 * 1024 * 1024),
                "Empty.txt": b"",
                "Broken.txt": b"\xff\xfe\x00 not text",
            }
        )
        for name in ("Huge.txt", "Empty.txt"):
            del self.expected[f"file:{self.key_name}:{name}"]
        item_id = f"file:{self.key_name}:Broken.txt"
        self.expected[item_id] = Expect("Handbook/Broken.txt", self._readers)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        headers = {
            "x-ratelimit-limit": "5000",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-reset": str(int(time.time()) + seconds),
        }
        return Answer(403, headers=headers, json={"message": "API rate limit exceeded for user"})

    def unauthorized(self) -> Answer:
        return Answer(401, json={"message": "Bad credentials"})

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        check(call.headers.get("x-github-api-version") == "2022-11-28", "the API version")
        check(call.headers.get("user-agent"), "GitHub refuses calls without a User-Agent")
        raw = "/contents/" in call.path
        check(call.headers["accept"] == (_RAW if raw else _JSON), "an unknown media type")

    @staticmethod
    def _missing(status: int = 404) -> Answer:
        return Answer(status, json={"message": "Not Found", "status": str(status)})

    def _list(self, call: Call, rows: list[Any], key: str | None = None) -> Answer:
        size, number = int(call.query.get("per_page", 30)), int(call.query.get("page", 1))
        check(1 <= size <= 100 and number >= 1, "per_page is at most 100")
        shown = rows[(number - 1) * size : number * size]
        body = shown if key is None else {"total_count": len(rows), key: shown}
        link = f'<https://api.github.com{call.path}?page={number + 1}>; rel="next"'
        more = number * size < len(rows)
        return Answer(200, json=body, headers={"link": link} if more else {})

    def _here(self, owner: str, repo: str) -> bool:
        return f"{owner}/{repo}".lower() == self.key_name

    @route("GET", "/repos/{owner}/{repo}")
    def _repository(self, call: Call, owner: str, repo: str) -> Answer:
        if not self._here(owner, repo):
            return self._missing()
        names = {"full_name": self.repo, "default_branch": "main"}
        shown = {"private": self.private, "visibility": "private" if self.private else "public"}
        return Answer(200, json={"id": 4711, **names, **shown})

    @route("GET", "/repos/{owner}/{repo}/collaborators", optional=(*_PAGE, "affiliation"))
    def _collaborators(self, call: Call, owner: str, repo: str) -> Answer:
        rights = {"pull": True, "push": False}
        return self._list(call, [{**self._user(n), "permissions": rights} for n in self.people])

    @staticmethod
    def _sha(*parts: Any) -> str:
        return hashlib.sha1(repr(parts).encode(), usedforsecurity=False).hexdigest()

    @route("GET", "/repos/{owner}/{repo}/git/ref/heads/main")
    def _branch(self, call: Call, owner: str, repo: str) -> Answer:
        commit = {"type": "commit", "sha": self._sha("commit", len(self.commits) - 1)}
        return Answer(200, json={"ref": "refs/heads/main", "object": commit})

    def _numbered(self, kind: str, sha: str) -> int | None:
        return {self._sha(kind, n): n for n in range(len(self.commits))}.get(sha)

    @route("GET", "/repos/{owner}/{repo}/git/commits/{sha}")
    def _one_commit(self, call: Call, owner: str, repo: str, sha: str) -> Answer:
        number = self._numbered("commit", sha)
        if number is None:
            return self._missing()
        tree = {"sha": self._sha("tree", number)}
        return Answer(200, json={"sha": sha, "tree": tree, "committer": {"date": iso(self.now)}})

    @route("GET", "/repos/{owner}/{repo}/git/trees/{sha}", optional=("recursive",))
    def _tree(self, call: Call, owner: str, repo: str, sha: str) -> Answer:
        number = self._numbered("tree", sha)
        check(number is not None and "recursive" in call.query, "an unknown tree")
        entries: list[dict[str, Any]] = [
            {
                "path": path,
                "mode": "100644",
                "type": "blob",
                "sha": self._sha(content),
                "size": len(content),
            }
            for path, content in self.commits[number or 0].items()
        ]
        folder = {"path": "docs", "mode": "040000", "type": "tree", "sha": self._sha("docs")}
        return Answer(200, json={"sha": sha, "tree": [folder, *entries], "truncated": False})

    @route("GET", "/repos/{owner}/{repo}/contents/{path:path}", optional=("ref",))
    def _content(self, call: Call, owner: str, repo: str, path: str) -> Answer:
        content = self.commits[-1].get(path)
        return self._missing() if content is None else Answer(200, content=content)

    @route(
        "GET",
        "/repos/{owner}/{repo}/issues",
        optional=(*_PAGE, "state", "sort", "direction", "since"),
    )
    def _issues(self, call: Call, owner: str, repo: str) -> Answer:
        order = [call.query.get(name) for name in ("state", "sort", "direction")]
        check(order == ["all", "updated", "asc"], f"an order the simulation lacks: {order}")
        since = datetime.fromisoformat(call.query["since"])
        rows = [
            issue
            for issue in sorted(
                filter(None, self.issues), key=lambda i: (i["updated_at"], i["number"])
            )
            if datetime.fromisoformat(issue["updated_at"]) >= since
        ]
        # The connector asks again from the last issue on, so that one comes twice anyway.
        self.paging.quirk_used = True
        return self._list(call, rows)

    @route("GET", "/repos/{owner}/{repo}/issues/{number}")
    def _one_issue(self, call: Call, owner: str, repo: str, number: str) -> Answer:
        issue = self.issues[int(number) - 1]
        return Answer(200, json=issue) if issue else self._missing(410)

    @route("GET", "/repos/{owner}/{repo}/issues/{number}/comments", optional=(*_PAGE, "since"))
    def _issue_comments(self, call: Call, owner: str, repo: str, number: str) -> Answer:
        return self._list(call, self.comments.get(("issues/comments", int(number)), []))

    @route("GET", "/repos/{owner}/{repo}/pulls/{number}/reviews", optional=_PAGE)
    def _reviews(self, call: Call, owner: str, repo: str, number: str) -> Answer:
        return self._list(call, self.comments.get(("pulls/reviews", int(number)), []))

    @route("GET", "/repos/{owner}/{repo}/pulls/{number}/comments", optional=_PAGE)
    def _remarks(self, call: Call, owner: str, repo: str, number: str) -> Answer:
        return self._list(call, self.comments.get(("pulls/comments", int(number)), []))

    @route("GET", "/user/installations", optional=_PAGE)
    def _installations(self, call: Call) -> Answer:
        rows = [{"id": 31, "suspended_at": None}, {"id": 32, "suspended_at": None}]
        return self._list(call, rows, "installations")

    @route("GET", "/user/installations/{installation}/repositories", optional=_PAGE)
    def _repositories(self, call: Call, installation: str) -> Answer:
        names = [self.repo, f"{self.owner}/Other", f"{self.owner}/Third"]
        rows = [{"full_name": name} for name in (names if installation == "32" else [])]
        return self._list(call, rows, "repositories")


SIMULATION = GitHub
