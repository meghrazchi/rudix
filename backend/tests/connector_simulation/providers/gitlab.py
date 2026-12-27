"""A private project on gitlab.com with files, issues, merge requests, and a wiki."""
# ruff: noqa: RUF012

from __future__ import annotations

import hashlib
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://docs.gitlab.com"
_API = "/api/v4/projects/{project}"
_PAGE = ("per_page", "page")
_KEYSET = ("pagination", "per_page")
_THREADS = ("scope", "state", "order_by", "sort", "updated_after")
_NOTES = (*_PAGE, "activity_filter", "order_by", "sort")
_ID = "4711"
_GUEST, _PLANNER, _REPORTER = 10, 15, 20


class GitLab(Service):
    key = "gitlab"
    docs = (
        f"{_DOCS}/api/rest/#pagination",
        f"{_DOCS}/api/projects/",
        f"{_DOCS}/api/repositories/#list-all-repository-trees-in-a-project",
        f"{_DOCS}/api/repository_files/#retrieve-a-raw-file-from-a-repository",
        f"{_DOCS}/api/branches/#retrieve-a-repository-branch",
        f"{_DOCS}/api/issues/#list-all-project-issues",
        f"{_DOCS}/api/merge_requests/#list-project-merge-requests",
        f"{_DOCS}/api/notes/",
        f"{_DOCS}/api/wikis/",
        f"{_DOCS}/api/project_members/#list-all-members-of-a-project",
        f"{_DOCS}/user/permissions/",
        f"{_DOCS}/user/gitlab_com/rate_limits/",
    )
    sign_in = SignIn(
        docs=(
            f"{_DOCS}/api/oauth2/",
            f"{_DOCS}/integration/oauth_provider/#view-all-authorized-applications",
        ),
        authorize_url="https://gitlab.com/oauth/authorize",
        token_url="https://gitlab.com/oauth/token",
        scopes=("read_api",),
        pkce=True,
        # The documentation's example of a refresh repeats redirect_uri. RFC 6749, section 6, has
        # no such field and the shared sign-in cannot send it: only a real account can tell.
        rotates=True,
        expires_in=7200,
        revoke=Revoke("POST", "https://gitlab.com/oauth/revoke", "form"),
        answer=lambda: {"created_at": 1607635748},
    )
    api_hosts = frozenset({"gitlab.com"})
    pages = 7
    main_route = "tree"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        # Deleted files and wiki pages arrive at once; no list names a deleted issue.
        "delete": Arrives.full,
        "access_lost": Arrives.next,
    }

    def seed(self) -> None:
        self.settings = {"projects": [_ID]}
        self.project = f"acme-{self.name}/docs/Handbook"
        # Path to content per commit.
        self.commits: list[dict[str, bytes]] = []
        self.threads: dict[str, list[dict[str, Any]]] = {"issues": [], "merge_requests": []}
        self.notes: dict[tuple[str, int], list[dict[str, Any]]] = {}
        self.wiki: dict[str, tuple[str, str]] = {}
        self.people = {200: 50, 201: _REPORTER, 202: _PLANNER, 203: _GUEST}
        self._commit(
            {
                "README.md": self.own("Welcome").encode(),
                "docs/Guide.txt": self.own("Read this first").encode(),
                "docs/logo.png": b"an image",
                "docs/Old.md": self.own("Old rules").encode(),
            }
        )
        self.first = self._thread("issues", "Printer", self.own("It smokes"))
        self.second = self._thread("issues", "Door", self.own("It squeaks"))
        self._thread("issues", "Salary", self.own("Nobody may know"), confidential=True)
        self._thread("merge_requests", "New door", self.own("It opens"))
        self._note("issues", 2, self.own("I oil it"))
        self._note("issues", 2, self.own("He is lazy"), internal=True)
        self._note("issues", 2, "changed the description", system=True)
        self._note("merge_requests", 1, self.own("Typo here"), position={"new_path": "a.txt"})
        self._expect_thread("issues", 2, self.own("It squeaks"), self.own("I oil it"))
        self._expect_thread("merge_requests", 1, self.own("It opens"), self.own("Typo here"))
        self._write_page("home", "home", self.own("Start here"))
        self._write_page("team/Rules", "Rules", self.own("Be kind"))

    # -- data ------------------------------------------------------------------------

    def _readers(self, role: int) -> frozenset[str]:
        return frozenset(str(number) for number, level in self.people.items() if level >= role)

    def _commit(self, changes: dict[str, bytes | None]) -> None:
        files = dict(self.commits[-1]) if self.commits else {}
        for path, content in changes.items():
            item_id = f"file:{_ID}:{path}"
            if content is None:
                del files[path]
                self.expected.pop(item_id, None)
                continue
            files[path] = content
            if path.endswith((".md", ".txt")):
                readers = self._readers(_REPORTER)
                self.expected[item_id] = Expect(f"Handbook/{path}", readers, content=content)
        self.commits.append(files)

    def _time(self) -> str:
        return millis(self.tick() if hasattr(self, "first") else self.early())

    @staticmethod
    def _user(number: int) -> dict[str, Any]:
        return {"id": number, "username": f"user{number}", "state": "active"}

    @staticmethod
    def _id(listing: str, number: int) -> str:
        kind, sign = ("issue", "#") if listing == "issues" else ("merge_request", "!")
        return f"{kind}:{_ID}{sign}{number}"

    def _thread(self, listing: str, title: str, text: str, *, confidential: bool = False) -> str:
        number, now = len(self.threads[listing]) + 1, self._time()
        self.threads[listing].append(
            {
                "id": 70_000 + number,
                "iid": number,
                "project_id": int(_ID),
                "title": title,
                "description": text,
                "state": "opened",
                "author": self._user(200),
                "labels": [],
                "user_notes_count": 0,
                "created_at": now,
                "updated_at": now,
                **({"confidential": confidential} if listing == "issues" else {}),
            }
        )
        self._expect_thread(listing, number, text)
        return self._id(listing, number)

    def _expect_thread(self, listing: str, number: int, *text: str) -> None:
        thread = self.threads[listing][number - 1]
        role = _REPORTER if listing == "merge_requests" else _GUEST
        role = _PLANNER if thread.get("confidential") else role
        title = f"{thread['title'] or 'Untitled'} ({'#' if listing == 'issues' else '!'}{number})"
        self.expected[self._id(listing, number)] = Expect(title, self._readers(role), text)

    def _note(self, listing: str, number: int, text: str, **extra: Any) -> None:
        now, notes = self._time(), self.notes.setdefault((listing, number), [])
        base = {"system": False, "internal": False, "confidential": False}
        notes.append(
            {
                "id": 80_000 + len(notes),
                "body": text,
                "author": self._user(201),
                "created_at": now,
                "updated_at": now,
                **base,
                **extra,
            }
        )
        if not extra.get("system"):
            self.threads[listing][number - 1]["user_notes_count"] += 1

    def _change(self, number: int, **changes: Any) -> None:
        self.threads["issues"][number - 1].update(changes, updated_at=self._time())

    def _write_page(self, slug: str, title: str, text: str) -> None:
        self.wiki[slug] = (title, text)
        self.expected[f"wiki:{_ID}:{slug}"] = Expect(title, self._readers(_GUEST), (text,))

    def add_item(self, title: str, text: str) -> str:
        return self._thread("issues", title, text)

    def edit(self) -> None:
        self._change(1, description=self.own("It is on fire"))
        self._expect_thread("issues", 1, self.own("It is on fire"))
        self._change(2, confidential=True)
        self._expect_thread("issues", 2, self.own("It squeaks"))
        self._commit({"README.md": self.own("Welcome back").encode()})
        self._write_page("home", "home", self.own("Start over there"))

    def new(self) -> None:
        super().new()
        self._thread("merge_requests", "Later", self.own("A later change"))
        self._commit({"docs/new/Rules.md": self.own("New rules").encode()})
        self._write_page("new", "New page", self.own("A new page"))

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("Olga did it")
        self._change(1, description=secret, confidential=True)
        self._expect_thread("issues", 1, secret)
        return secret

    def rename(self) -> None:
        self._change(1, title="Printer is gone")
        self._expect_thread("issues", 1, self.own("It smokes"))

    def move(self) -> None:
        """A file in another folder is another item."""
        content = self.commits[-1]["docs/Old.md"]
        self._commit({"docs/Old.md": None, "archive/Old.md": content})

    def delete(self) -> None:
        self._commit({"docs/Guide.txt": None})
        self.threads["issues"][1] = {}
        del self.expected[self.second], self.wiki["home"], self.expected[f"wiki:{_ID}:home"]

    def access_lost(self) -> None:
        """One person leaves, another one becomes a Guest."""
        del self.people[202]
        self.people[201] = _GUEST
        for item_id, want in self.expected.items():
            role = _GUEST
            if item_id.startswith(("file:", "merge_request:")):
                role = _REPORTER
            elif item_id.endswith("#3"):
                role = _PLANNER
            readers = self._readers(role)
            self.expected[item_id] = Expect(want.title, readers, want.text, want.content)

    def add_sparse(self) -> None:
        self._thread("issues", "", "")
        thread = self.threads["issues"][-1]
        thread.update(title=None, description=None, author=None)
        del thread["labels"]
        self._expect_thread("issues", thread["iid"], "ghost")

    def add_odd(self) -> None:
        self._commit(
            {
                "Huge.txt": b"x" * (3 * 1024 * 1024),
                "Empty.txt": b"",
                "Broken.txt": b"\xff\xfe\x00 not text",
            }
        )
        del self.expected[f"file:{_ID}:Empty.txt"]
        for name in ("Huge.txt", "Broken.txt"):
            readers = self._readers(_REPORTER)
            self.expected[f"file:{_ID}:{name}"] = Expect(f"Handbook/{name}", readers)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        headers = {
            "Retry-After": str(seconds),
            "RateLimit-Limit": "100",
            "RateLimit-Remaining": "0",
            "RateLimit-Reset": str(int(time.time()) + seconds),
        }
        return Answer(429, headers=headers, text="Retry later\n")

    def unauthorized(self) -> Answer:
        return Answer(
            401, json={"error": "invalid_token", "error_description": "Token was revoked."}
        )

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"message": "404 Not found"})

    @staticmethod
    def _size(call: Call) -> int:
        size = int(call.query.get("per_page", 20))
        check(1 <= size <= 100, "per_page is at most 100")
        return size

    @staticmethod
    def _next(call: Call, **position: Any) -> dict[str, str]:
        address = f"https://gitlab.com{call.path}?{urlencode({**call.query, **position})}"
        return {"link": f'<{address}>; rel="next"'}

    def _numbered(self, call: Call, rows: list[Any]) -> Answer:
        size, number = self._size(call), int(call.query.get("page", 1))
        check(number >= 1, "pages start at 1")
        more = number * size < len(rows)
        headers = self._next(call, page=number + 1) if more else {}
        return Answer(200, json=rows[(number - 1) * size : number * size], headers=headers)

    def _keyset(
        self, call: Call, listing: str, rows: list[Any], name: str, *, main: bool = False
    ) -> Answer:
        check(call.query.get("pagination") == "keyset", "keyset paging must be asked for")
        shown, token = self.paging.cut(
            listing, rows, limit=self._size(call), token=call.query.get(name), main=main
        )
        return Answer(200, json=shown, headers=self._next(call, **{name: token}) if token else {})

    @route("GET", _API)
    def _project(self, call: Call, project: str) -> Answer:
        if project != _ID:
            return self._missing()
        levels = ("repository", "issues", "merge_requests", "wiki")
        return Answer(
            200,
            json={
                "id": int(_ID),
                "path_with_namespace": self.project,
                "default_branch": "release/1",
                "empty_repo": False,
                "visibility": "private",
                "created_at": "2020-01-02T03:04:05.678Z",
                **{f"{name}_access_level": "enabled" for name in levels},
            },
        )

    @route("GET", f"{_API}/members/all", optional=_PAGE)
    def _members(self, call: Call, project: str) -> Answer:
        rows = [{**self._user(n), "access_level": level} for n, level in self.people.items()]
        return self._numbered(call, rows)

    @staticmethod
    def _blob(content: bytes) -> str:
        """The id Git gives to a file."""
        return hashlib.sha1(
            b"blob %d\x00" % len(content) + content, usedforsecurity=False
        ).hexdigest()

    @staticmethod
    def _sha(*parts: Any) -> str:
        return hashlib.sha1(repr(parts).encode(), usedforsecurity=False).hexdigest()

    @route("GET", f"{_API}/repository/branches/{{branch:path}}")
    def _branch(self, call: Call, project: str, branch: str) -> Answer:
        check("release%2F1" in str(call.request.url), "a branch name is encoded as one part")
        commit = {
            "id": self._sha("commit", len(self.commits) - 1),
            "committed_date": millis(self.now),
        }
        return Answer(200, json={"name": branch, "default": True, "commit": commit})

    def _entries(self, files: dict[str, bytes], folder: str, recursive: bool) -> list[Any]:
        """Folders first, as Git walks them; the id of a folder follows from what is in it."""
        inside = {path: text for path, text in files.items() if path.startswith(folder)}
        folders: dict[str, dict[str, bytes]] = {}
        blobs = []
        for path, content in inside.items():
            parts = path.removeprefix(folder).split("/")
            for depth in range(1, len(parts)):
                folders.setdefault(folder + "/".join(parts[:depth]), {})[path] = content
            if recursive or len(parts) == 1:
                blobs.append((path, "100644", "blob", self._blob(content)))
        trees = [
            (path, "040000", "tree", self._sha("tree", sorted(held.items())))
            for path, held in folders.items()
            if recursive or "/" not in path.removeprefix(folder)
        ]
        return [
            {"id": sha, "name": path.split("/")[-1], "type": kind, "path": path, "mode": mode}
            for path, mode, kind, sha in [*sorted(trees), *sorted(blobs)]
        ]

    @route(
        "GET",
        f"{_API}/repository/tree",
        optional=(*_KEYSET, "page_token", "path", "ref", "recursive"),
    )
    def _tree(self, call: Call, project: str) -> Answer:
        known = {self._sha("commit", n): files for n, files in enumerate(self.commits)}
        ref, path = call.query.get("ref", ""), call.query.get("path", "")
        if ref not in known:
            return self._missing()
        recursive = call.query.get("recursive") == "true"
        rows = self._entries(known[ref], f"{path}/" if path else "", recursive)
        if path and not rows:
            return self._missing()
        listing = f"tree {ref} {path} {recursive}"
        return self._keyset(call, listing, rows, "page_token", main=True)

    @route("GET", f"{_API}/repository/files/{{path:path}}/raw", optional=("ref", "lfs"))
    def _raw(self, call: Call, project: str, path: str) -> Answer:
        content = self.commits[-1].get(path)
        return self._missing() if content is None else Answer(200, content=content)

    def _updated(self, call: Call, listing: str) -> list[Any]:
        order = [call.query.get(name) for name in ("scope", "state", "order_by", "sort")]
        check(order == ["all", "all", "updated_at", "asc"], f"an order without a rule: {order}")
        since = datetime.fromisoformat(call.query["updated_after"])
        return [
            thread
            for thread in sorted(
                filter(None, self.threads[listing]), key=lambda t: (t["updated_at"], t["iid"])
            )
            if datetime.fromisoformat(thread["updated_at"]) >= since
        ]

    @route("GET", f"{_API}/issues", optional=(*_KEYSET, *_THREADS, "cursor"))
    def _issues(self, call: Call, project: str) -> Answer:
        listing = f"issues {call.query.get('updated_after')}"
        return self._keyset(call, listing, self._updated(call, "issues"), "cursor")

    @route("GET", f"{_API}/merge_requests", optional=(*_PAGE, *_THREADS))
    def _merge_requests(self, call: Call, project: str) -> Answer:
        return self._numbered(call, self._updated(call, "merge_requests"))

    def _one(self, listing: str, number: str) -> Answer:
        thread = self.threads[listing][int(number) - 1]
        return Answer(200, json=thread) if thread else self._missing()

    def _said(self, call: Call, listing: str, number: str) -> Answer:
        order = [call.query.get(name) for name in ("order_by", "sort", "activity_filter")]
        check(order == ["created_at", "asc", "only_comments"], f"an unknown order {order}")
        rows = self.notes.get((listing, int(number)), [])
        return self._numbered(call, [note for note in rows if not note["system"]])

    @route("GET", f"{_API}/issues/{{number}}")
    def _one_issue(self, call: Call, project: str, number: str) -> Answer:
        return self._one("issues", number)

    @route("GET", f"{_API}/merge_requests/{{number}}")
    def _one_merge_request(self, call: Call, project: str, number: str) -> Answer:
        return self._one("merge_requests", number)

    @route("GET", f"{_API}/issues/{{number}}/notes", optional=_NOTES)
    def _issue_notes(self, call: Call, project: str, number: str) -> Answer:
        return self._said(call, "issues", number)

    @route("GET", f"{_API}/merge_requests/{{number}}/notes", optional=_NOTES)
    def _merge_request_notes(self, call: Call, project: str, number: str) -> Answer:
        return self._said(call, "merge_requests", number)

    def _page(self, slug: str, *, content: bool) -> dict[str, Any]:
        title, text = self.wiki[slug]
        shown = {"content": text, "encoding": "UTF-8"} if content else {}
        return {"format": "markdown", "slug": slug, "title": title, **shown}

    @route("GET", f"{_API}/wikis", optional=("with_content",))
    def _wikis(self, call: Call, project: str) -> Answer:
        full = call.query.get("with_content") in ("true", "1")
        return Answer(200, json=[self._page(slug, content=full) for slug in self.wiki])

    @route("GET", f"{_API}/wikis/{{slug:path}}", optional=("render_html", "version"))
    def _wiki_page(self, call: Call, project: str, slug: str) -> Answer:
        check("/" not in str(call.request.url).split("/wikis/")[1], "a slug is encoded as one part")
        return (
            Answer(200, json=self._page(slug, content=True))
            if slug in self.wiki
            else (self._missing())
        )

    @route(
        "GET",
        "/api/v4/projects",
        optional=(
            *_KEYSET,
            "membership",
            "min_access_level",
            "simple",
            "order_by",
            "sort",
            "id_after",
            "search",
        ),
    )
    def _projects(self, call: Call) -> Answer:
        check(call.query.get("pagination") == "keyset", "more than 50,000 need keyset paging")
        check(call.query.get("order_by") == "id", "projects have keyset paging by id only")
        ids = [n for n in (7, 8, int(_ID)) if n > int(call.query.get("id_after", 0))]
        shown = ids[: self._size(call)]
        rows = [{"id": n, "path_with_namespace": f"acme-{self.name}/p{n}"} for n in shown]
        more = len(shown) < len(ids)
        return Answer(200, json=rows, headers=self._next(call, id_after=shown[-1]) if more else {})


SIMULATION = GitLab
