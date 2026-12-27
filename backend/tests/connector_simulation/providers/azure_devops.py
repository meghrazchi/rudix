"""An Azure DevOps organization with a private project and a small public one."""
# ruff: noqa: RUF012

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any

from tests.connector_simulation.graph import microsoft_sign_in, stable_id
from tests.connector_simulation.service import PUBLIC, UNKNOWN, Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://learn.microsoft.com/en-us/rest/api/azure/devops"
_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
_SCOPES = tuple(f"{_RESOURCE}/vso.{name}" for name in ("profile", "work", "wiki", "code"))
_ACCOUNTS = "app.vssps.visualstudio.com"
_API = "/{org}/{project}/_apis"
_REPO = f"{_API}/git/repositories/{{repo}}"
_VERSION = ("api-version",)
_AT = ("versionDescriptor.version", "versionDescriptor.versionType")
_QUERY = re.compile(
    r"SELECT \[System\.Id\] FROM WorkItems WHERE \[System\.TeamProject\] = @project "
    r"AND \[System\.Id\] > (\d+) AND \[System\.ChangedDate\] >= '([^']+)' "
    r"ORDER BY \[System\.Id\] ASC"
)
_NO_PAGES = "a query has no pages: the connector asks for the numbers above the last one"


def _error(status: int, kind: str, **headers: str) -> Answer:
    names = {name.replace("_", "-"): value for name, value in headers.items()}
    return Answer(status, json={"message": "simulated", "typeKey": kind}, headers=names)


def _values(rows: list[Any], **more: Any) -> Answer:
    return Answer(200, json={"count": len(rows), "value": rows, **more})


class AzureDevOps(Service):
    key = "azure_devops"
    docs = (
        f"{_DOCS}/?view=azure-devops-rest-7.1",
        "https://learn.microsoft.com/en-us/azure/devops/integrate/concepts/rate-limits",
        "https://learn.microsoft.com/en-us/azure/devops/integrate/get-started/authentication/entra-oauth",
    )
    sign_in = microsoft_sign_in(
        "organizations", ("offline_access", *_SCOPES), prompt="select_account"
    )
    api_hosts = frozenset({"dev.azure.com", _ACCOUNTS})
    pages = 7
    main_route = "wiql"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {
        "endless_pages": _NO_PAGES,
        "empty_page": _NO_PAGES,
        "repeated_item": _NO_PAGES,
    }

    def seed(self) -> None:
        self.org = f"acme-{self.name}"
        self.main, self.open = stable_id(self.name, "main"), stable_id(self.name, "open")
        self.projects = {
            self.main: {"name": "Team Handbook", "visibility": "private"},
            self.open: {"name": "Open", "visibility": "public"},
        }
        self.settings = {
            "projects": [f"{self.org}/{self.main}", f"{self.org}/{self.open}"],
            "include_pull_requests": True,
        }
        self.repo, self.wiki = stable_id(self.name, "repo"), stable_id(self.name, "wiki")
        # Files of every commit, per repository.
        self.commits: dict[str, list[tuple[str, dict[str, bytes]]]] = {self.repo: [], self.wiki: []}
        self.items: dict[int, dict[str, Any]] = {}
        self.homes: dict[int, str] = {}
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.bin: list[int] = []
        self._commit(
            self.repo,
            {
                "/README.md": self.own("Welcome").encode(),
                "/docs/Guide.txt": self.own("Read this first").encode(),
                "/src/main.py": b"print()",
            },
        )
        self._commit(
            self.wiki,
            {
                "/Home.md": self.own("Start here").encode(),
                "/Team/On%2Dcall-plan.md": self.own("Who is awake").encode(),
                "/.attachments/logo.png": b"an image",
                "/.order": b"Home",
            },
        )
        self.first = self._work_item("Printer", self.own("It smokes"))
        self.second = self._work_item("Door", self.own("It squeaks"))
        self._say(2, self.own("I oil it"))
        self._expect(self.second, "Door (#2)", self.own("It squeaks"), self.own("I oil it"))
        self.outside = self._work_item("Roadmap", self.own("For everybody"), home=self.open)
        now = self._time()
        self.pull = {
            "pullRequestId": 7,
            "title": "Fix the guide",
            "description": self.own("A better guide"),
            "status": "active",
            "creationDate": now,
            "createdBy": self._user("Vera"),
            "repository": {"id": self.repo, "name": "Handbook"},
        }
        self._expect(
            f"pull:{self.org}/{self.main}:{self.repo}:7",
            "Fix the guide (!7)",
            self.own("A better guide"),
            self.own("Looks good"),
        )

    # -- data ------------------------------------------------------------------------

    def _expect(self, item_id: str, title: str, *text: str, content: bytes | None = None) -> None:
        home = item_id.split(":")[1].split("/")[1]
        readers = PUBLIC if self.projects[home]["visibility"] == "public" else UNKNOWN
        self.expected[item_id] = Expect(title, readers, text, content)

    def _commit(self, repo: str, changes: dict[str, bytes | None]) -> None:
        history = self.commits[repo]
        files = dict(history[-1][1]) if history else {}
        kind, name = ("page", "Handbook wiki") if repo == self.wiki else ("file", "Handbook")
        for path, content in changes.items():
            item_id = f"{kind}:{self.org}/{self.main}:{repo}:{path}"
            if content is None:
                del files[path]
                self.expected.pop(item_id, None)
                continue
            files[path] = content
            if path.endswith((".md", ".txt")):
                shown = path
                if kind == "page":
                    shown = path.removesuffix(".md").replace("-", " ").replace("%2D", "-")
                self._expect(item_id, f"{name}{shown}", content=content)
        history.append((self._time(), files))

    def _time(self) -> str:
        return iso(self.tick() if hasattr(self, "pull") else self.early())

    def _user(self, name: str) -> dict[str, Any]:
        return {"displayName": name, "uniqueName": self.person(name), "id": stable_id(name)}

    def _work_item(self, title: str, text: str, *, home: str = "") -> str:
        number, now, home = len(self.homes) + 1, self._time(), home or self.main
        name = self.projects[home]["name"]
        self.homes[number] = home
        self.items[number] = {
            "System.Id": number,
            "System.Title": title,
            "System.Description": f"<div>{text}</div>",
            "System.WorkItemType": "Issue",
            "System.State": "To Do",
            "System.AreaPath": name,
            "System.TeamProject": name,
            "System.CreatedBy": self._user("Vera"),
            "System.CreatedDate": now,
            "System.ChangedDate": now,
            "System.CommentCount": 0,
        }
        item_id = f"workitem:{self.org}/{home}:{number}"
        self._expect(item_id, f"{title} (#{number})", text)
        return item_id

    def _say(self, number: int, text: str) -> None:
        now = self._time()
        rows = self.comments.setdefault(number, [])
        rows.append(
            {
                "workItemId": number,
                "id": 80_000 + len(rows),
                "text": f"<p>{text}</p>",
                "createdBy": self._user("Olga"),
                "createdDate": now,
                "format": "html",
            }
        )
        self.items[number].update(
            {"System.CommentCount": len(rows), "System.ChangedDate": now},
        )

    def add_item(self, title: str, text: str) -> str:
        return self._work_item(title, text)

    def edit(self) -> None:
        text = self.own("It is on fire")
        self.items[1].update(
            {"System.Description": f"<p>{text}</p>", "System.ChangedDate": self._time()}
        )
        self._expect(self.first, "Printer (#1)", text)
        self._commit(self.repo, {"/README.md": self.own("Welcome back").encode()})
        self._commit(self.wiki, {"/Home.md": self.own("Start again").encode()})

    def new(self) -> None:
        super().new()
        self._commit(self.wiki, {"/New-rules.md": self.own("New rules").encode()})

    def rename(self) -> None:
        self.items[1].update(
            {"System.Title": "Printer is gone", "System.ChangedDate": self._time()}
        )
        self._expect(self.first, "Printer is gone (#1)", self.own("It smokes"))

    def move(self) -> None:
        """A page below another one is another file."""
        content = self.commits[self.wiki][-1][1]["/Home.md"]
        self._commit(self.wiki, {"/Home.md": None, "/Team/Home.md": content})

    def delete(self) -> None:
        self._commit(self.repo, {"/docs/Guide.txt": None})
        del self.items[2]
        self.bin.append(2)
        del self.expected[self.second]

    def access_lost(self) -> None:
        self.projects[self.open]["visibility"] = "private"
        self._expect(self.outside, "Roadmap (#3)", self.own("For everybody"))

    def add_sparse(self) -> None:
        item_id = self._work_item("Bare", "")
        fields = self.items[len(self.items)]
        for name in ("Description", "CreatedBy", "CommentCount", "AreaPath"):
            del fields[f"System.{name}"]
        self._expect(item_id, "Bare (#4)", "Unknown")

    def add_odd(self) -> None:
        odd = {
            "/Huge.txt": b"x" * (3 * 1024 * 1024),
            "/Empty.txt": b"",
            "/Broken.txt": b"\xff\xfe\x00 not text",
        }
        self._commit(self.repo, dict(odd))
        # The list of files has no sizes, so these are known by name but have no document.
        for path in odd:
            self._expect(f"file:{self.org}/{self.main}:{self.repo}:{path}", f"Handbook{path}")

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return _error(429, "RequestBlockedException", retry_after=str(seconds))

    def unauthorized(self) -> Answer:
        return Answer(401, content=b"", headers={"www-authenticate": "Bearer"})

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        wanted = "7.1-preview.4" if call.path.endswith("/comments") else "7.1"
        check(call.query.get("api-version") == wanted, "the API version")

    def _project(self, org: str, project: str) -> dict[str, Any] | None:
        return self.projects.get(project) if org == self.org else None

    @route("GET", "/_apis/profile/profiles/me", query=_VERSION, host=_ACCOUNTS)
    def _profile(self, call: Call) -> Answer:
        return Answer(200, json={"id": stable_id(self.name, "me"), "displayName": "Vera"})

    @route("GET", "/_apis/accounts", query=(*_VERSION, "memberId"), host=_ACCOUNTS)
    def _accounts(self, call: Call) -> Answer:
        check(call.query["memberId"] == stable_id(self.name, "me"), "another person")
        return _values([{"accountId": stable_id(self.org), "accountName": self.org}])

    @route("GET", "/{org}/_apis/projects", query=_VERSION, optional=("$top", "$skip"))
    def _list_projects(self, call: Call, org: str) -> Answer:
        top, skip = int(call.query.get("$top", 100)), int(call.query.get("$skip", 0))
        rows = [{"id": key, **project} for key, project in self.projects.items()]
        return _values(rows[skip : skip + top])

    @route("GET", "/{org}/_apis/projects/{project}", query=_VERSION)
    def _one_project(self, call: Call, org: str, project: str) -> Answer:
        found = self._project(org, project)
        if found is None:
            return _error(404, "ProjectDoesNotExistException")
        return Answer(200, json={"id": project, "state": "wellFormed", **found})

    @route("POST", f"{_API}/wit/wiql", query=_VERSION, optional=("$top", "timePrecision"))
    def _wiql(self, call: Call, org: str, project: str) -> Answer:
        match = _QUERY.fullmatch(call.json["query"])
        check(match is not None and call.query.get("timePrecision") == "true", "the query")
        assert match is not None
        after, since = int(match[1]), datetime.fromisoformat(match[2])
        rows = [
            {"id": number, "url": f"https://dev.azure.com/{org}/_apis/wit/workItems/{number}"}
            for number, fields in sorted(self.items.items())
            if self.homes[number] == project
            and number > after
            and datetime.fromisoformat(fields["System.ChangedDate"]) >= since
        ]
        top = int(call.query.get("$top", 20_000))
        return Answer(200, json={"queryType": "flat", "workItems": rows[:top]})

    @route("POST", f"{_API}/wit/workitemsbatch", query=_VERSION)
    def _batch(self, call: Call, org: str, project: str) -> Answer:
        ids = call.json["ids"]
        check(1 <= len(ids) <= 200 and call.json["errorPolicy"] == "omit", "the batch")
        rows = [
            {"id": number, "rev": 1, "fields": self.items[number]} if number in self.items else None
            for number in ids
        ]
        return _values(rows)

    @route(
        "GET",
        f"{_API}/wit/workItems/{{number}}/comments",
        query=_VERSION,
        optional=("$top", "order", "continuationToken"),
    )
    def _comments(self, call: Call, org: str, project: str, number: str) -> Answer:
        check(1 <= int(call.query["$top"]) <= 200, "$top is at most 200")
        rows = self.comments.get(int(number), [])
        page, token = self.paging.cut(
            f"comments/{number}",
            rows,
            limit=int(call.query["$top"]),
            token=call.query.get("continuationToken"),
        )
        more = {"continuationToken": token} if token else {}
        return Answer(200, json={"totalCount": len(rows), "comments": page, **more})

    @route("GET", f"{_API}/wit/recyclebin", query=_VERSION)
    def _recyclebin(self, call: Call, org: str, project: str) -> Answer:
        rows = [{"id": str(n), "type": "Issue"} for n in self.bin if self.homes[n] == project]
        return Answer(200, json=rows)

    def _repository(self) -> dict[str, Any]:
        return {"id": self.repo, "name": "Handbook", "defaultBranch": "refs/heads/main"}

    @route("GET", f"{_API}/git/repositories", query=_VERSION)
    def _repositories(self, call: Call, org: str, project: str) -> Answer:
        return _values([self._repository()] if project == self.main else [])

    @route("GET", _REPO, query=_VERSION)
    def _one_repository(self, call: Call, org: str, project: str, repo: str) -> Answer:
        return Answer(200, json=self._repository())

    def _wiki(self) -> dict[str, Any]:
        return {
            "id": self.wiki,
            "name": "Handbook wiki",
            "type": "projectWiki",
            "mappedPath": "/",
            "repositoryId": self.wiki,
            "versions": [{"version": "wikiMaster"}],
        }

    @route("GET", f"{_API}/wiki/wikis", query=_VERSION)
    def _wikis(self, call: Call, org: str, project: str) -> Answer:
        return _values([self._wiki()] if project == self.main else [])

    @route("GET", f"{_API}/wiki/wikis/{{wiki}}", query=_VERSION)
    def _one_wiki(self, call: Call, org: str, project: str, wiki: str) -> Answer:
        return Answer(200, json=self._wiki())

    @staticmethod
    def _sha(*parts: Any) -> str:
        return hashlib.sha1(repr(parts).encode(), usedforsecurity=False).hexdigest()

    def _branch(self, repo: str) -> str:
        return "wikiMaster" if repo == self.wiki else "main"

    @route(
        "GET",
        f"{_REPO}/commits",
        query=(
            *_VERSION,
            "searchCriteria.itemVersion.version",
            "searchCriteria.itemVersion.versionType",
        ),
        optional=("searchCriteria.$top",),
    )
    def _commits(self, call: Call, org: str, project: str, repo: str) -> Answer:
        named = [call.query[f"searchCriteria.itemVersion.{x}"] for x in ("version", "versionType")]
        check(named == [self._branch(repo), "branch"], "an unknown branch")
        number = len(self.commits[repo]) - 1
        who = {"name": "Vera", "email": "", "date": self.commits[repo][number][0]}
        return _values([{"commitId": self._sha(repo, number), "committer": who}])

    @route(
        "GET",
        f"{_REPO}/items",
        query=(*_VERSION, *_AT),
        optional=("scopePath", "path", "recursionLevel"),
    )
    def _items(self, call: Call, org: str, project: str, repo: str) -> Answer:
        version, kind = (call.query[name] for name in _AT)
        history = self.commits[repo]
        if "path" in call.query:
            check([version, kind] == [self._branch(repo), "branch"], "an unknown branch")
            check(call.headers["accept"] == "application/octet-stream", "the media type")
            content = history[-1][1].get(call.query["path"])
            if content is None:
                return _error(404, "GitItemNotFoundException")
            head = {"content-type": "application/octet-stream"}
            return Answer(200, content=content, headers=head)
        check(call.query.get("recursionLevel") == "full" and kind == "commit", "the list")
        files = {self._sha(repo, n): entry[1] for n, entry in enumerate(history)}.get(version)
        if files is None:
            return _error(404, "GitUnresolvableToCommitException")
        folder = {"objectId": self._sha("/"), "gitObjectType": "tree", "path": "/"}
        rows = [
            {"objectId": self._sha(content), "gitObjectType": "blob", "path": path}
            for path, content in files.items()
        ]
        return _values([{**folder, "isFolder": True}, *rows])

    @route(
        "GET",
        f"{_REPO}/pullrequests",
        query=_VERSION,
        optional=(
            "$top",
            "$skip",
            "searchCriteria.status",
            "searchCriteria.minTime",
            "searchCriteria.queryTimeRangeType",
        ),
    )
    def _pulls(self, call: Call, org: str, project: str, repo: str) -> Answer:
        kind = call.query["searchCriteria.queryTimeRangeType"]
        check(kind in ("created", "closed"), "the time range")
        rows = [self.pull] if kind == "created" else []
        skip, top = int(call.query["$skip"]), int(call.query["$top"])
        return _values(rows[skip : skip + top])

    @route("GET", f"{_REPO}/pullrequests/{{number}}", query=_VERSION)
    def _one_pull(self, call: Call, org: str, project: str, repo: str, number: str) -> Answer:
        return Answer(200, json=self.pull)

    @route("GET", f"{_REPO}/pullRequests/{{number}}/threads", query=_VERSION)
    def _threads(self, call: Call, org: str, project: str, repo: str, number: str) -> Answer:
        said = {
            "id": 1,
            "commentType": "text",
            "content": self.own("Looks good"),
            "author": self._user("Olga"),
            "publishedDate": self.pull["creationDate"],
        }
        vote = {**said, "id": 1, "commentType": "system", "content": "Olga voted 10"}
        return _values([{"id": 1, "comments": [said]}, {"id": 2, "comments": [vote]}])


SIMULATION = AzureDevOps
