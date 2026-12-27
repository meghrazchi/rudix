"""A Linear workspace."""
# ruff: noqa: RUF012

from __future__ import annotations

from datetime import timedelta
from typing import Any

from tests.connector_simulation.graph import stable_id
from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.providers._linear_graphql import Engine, parse
from tests.connector_simulation.service import Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://linear.app/developers"
Row = dict[str, Any]


def _error(status: int, code: str, **headers: str) -> Answer:
    error = {"message": "simulated", "path": [], "extensions": {"code": code}}
    return Answer(status, json={"errors": [error]}, headers=headers)


class Linear(Service):
    key = "linear"
    docs = (
        f"{_DOCS}/graphql",
        f"{_DOCS}/pagination",
        f"{_DOCS}/filtering",
        f"{_DOCS}/rate-limiting",
        "https://github.com/linear/linear/blob/master/packages/sdk/src/schema.graphql",
        "https://linear.app/docs/private-teams",
        "https://linear.app/docs/members-roles",
        "https://linear.app/docs/delete-archive-issues",
    )
    sign_in = SignIn(
        docs=(f"{_DOCS}/oauth-2-0-authentication",),
        authorize_url="https://linear.app/oauth/authorize",
        token_url="https://api.linear.app/oauth/token",
        scopes=("read",),
        scope_separator=",",
        pkce=True,
        rotates=True,
        expires_in=86_399,
        revoke=Revoke("POST", "https://api.linear.app/oauth/revoke", "form"),
        answer=lambda: {"scope": "read"},
    )
    api_hosts = frozenset({"api.linear.app"})
    pages = 6
    main_route = "issues"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        # A hidden team shows no changes: its absence asks for a full pass.
        "access_lost": Arrives.second,
    }

    def seed(self) -> None:
        self.seeded = False
        self.rows: dict[str, list[Row]] = {
            kind: [] for kind in ("users", "teams", "issues", "projects", "documents")
        }
        self.olga = self._user("olga", admin=True)
        self.ben = self._user("ben")
        self.gina = self._user("gina", guest=True)
        self._user("zoe", active=False)
        bot = self._user("robot", app=True)
        self.eng = self._team("ENG", "public", self.olga, self.gina, bot)
        self.sec = self._team("SEC", "private", self.olga, self.ben)
        self.ops = self._team("OPS", "public", self.ben)
        hidden = self._team("HID", "private", self.ben)
        self.settings = {"team_ids": [self.eng["id"], self.sec["id"]]}

        self.first = self._issue(self.eng, "Login fails", self.own("The page stays white"))
        self._comment(self.first, self.own("Seen on Safari too"), user=self.gina)
        self.second = self._issue(self.sec, "Rotate keys", self.own("Every quarter"))
        self.third = self._issue(self.eng, "Old bug", self.own("Closed long ago"))
        self.third["archivedAt"] = self.third["updatedAt"]
        self.fourth = self._issue(self.eng, "Many opinions", self.own("Talk here"))
        for number in range(60):
            self._comment(self.fourth, self.own(f"opinion {number} of 60"), user=self.ben)
        self._issue(self.sec, "Threat model", self.own("Write it down"))
        self._issue(self.ops, "Not chosen", self.own("Stays out"), expected=False)
        self._issue(hidden, "Invisible", self.own("Nobody told us"), expected=False)

        self.project = self._project([self.eng, hidden], "Apollo", self.own("To the moon"))
        self._update(self.project, self.own("Engines work"))
        self._project([self.ops], "Not ours", self.own("Stays out"), expected=False)
        self.plan = self._document("Flight plan", self.own("Up"), project=self.project)
        self.guide = self._document("Runbook", self.own("Turn it off"), team=self.sec)
        self._document("Diary", self.own("Private"), personal=True)
        self._document("Of nobody", self.own("Stays out"), team=self.ops, expected=False)
        self.seeded = True

    # -- data ----------------------------------------------------------------------------

    def _row(self, kind: str, label: str, **values: Any) -> Row:
        rows = self.rows.get(kind, [])
        moment = self.tick() if self.seeded else self.early()
        row = {
            "id": stable_id(self.name, kind, label, str(len(rows))),
            "createdAt": millis(moment),
            "updatedAt": millis(moment),
            "archivedAt": None,
            **values,
        }
        rows.append(row)
        return row

    def _user(self, name: str, **values: bool) -> Row:
        flags = {"active": True, "admin": False, "app": False, "guest": False, **values}
        email = self.person(name)
        return self._row("users", name, name=name, displayName=name, email=email, **flags)

    def _team(self, key: str, visibility: str, *members: Row) -> Row:
        return self._row(
            "teams",
            key,
            name=self.own(f"Team {key}"),
            key=key,
            visibility=visibility,
            members=list(members),
        )

    def _readers(self, *teams: Row) -> frozenset[str]:
        """Members of a team read it, and everybody but guests reads a public one."""
        people = [user for team in teams for user in team["members"]]
        if any(team["visibility"] == "public" for team in teams):
            people += [user for user in self.rows["users"] if not user["guest"]]
        return frozenset(u["email"] for u in people if u["active"] and not u["app"])

    def _expect_issue(self, issue: Row) -> str:
        item_id = f"issue:{issue['id']}"
        texts = [issue["description"] or "", *(c["body"] for c in issue["comments"])]
        title = f"{issue['identifier']} {issue['title']}".replace("\x00", "").strip()
        self.expected[item_id] = Expect(title, self._readers(issue["team"]), (title, *texts))
        return item_id

    def _issue(self, team: Row, title: str, text: str | None, *, expected: bool = True) -> Row:
        number = len(self.rows["issues"]) + 1
        identifier = f"{team['key']}-{number}"
        issue = self._row(
            "issues",
            title,
            identifier=identifier,
            title=title,
            description=text,
            url=f"https://linear.app/{self.name}/issue/{identifier}",
            trashed=None,
            priority=2,
            priorityLabel="High",
            team=team,
            state={"id": "s1", "name": "In Progress", "type": "started"},
            assignee=self.olga,
            project=None,
            labels=[{"id": "l1", "name": "Bug", "createdAt": "", "updatedAt": ""}],
            comments=[],
        )
        if expected:
            self._expect_issue(issue)
        return issue

    def _comment(self, issue: Row, text: str, **author: Row) -> None:
        moment = millis(self.tick() if self.seeded else self.early())
        issue["comments"].append(
            {
                "id": stable_id(self.name, "comment", text),
                "createdAt": moment,
                "updatedAt": moment,
                "archivedAt": None,
                "body": text,
                **author,
            }
        )
        self._expect_issue(issue)

    def _expect_project(self, project: Row) -> None:
        # The hidden team is not reported, so its people are not either.
        teams = [team for team in project["teams"] if self._sees("Team", team)]
        updates = [update["body"] for update in project["projectUpdates"]]
        self.expected[f"project:{project['id']}"] = Expect(
            project["name"], self._readers(*teams), (project["name"], project["content"], *updates)
        )

    def _project(self, teams: list[Row], name: str, text: str, *, expected: bool = True) -> Row:
        project = self._row(
            "projects",
            name,
            name=name,
            description="",
            content=text,
            url=f"https://linear.app/{self.name}/project/{name.lower()}",
            trashed=None,
            health="onTrack",
            startDate="2026-01-01",
            targetDate=None,
            status={"id": "p1", "name": "Started", "type": "started"},
            lead=self.ben,
            teams=teams,
            projectUpdates=[],
        )
        if expected:
            self._expect_project(project)
        return project

    def _update(self, project: Row, text: str) -> None:
        moment = millis(self.tick() if self.seeded else self.early())
        project["projectUpdates"].append(
            {
                "id": stable_id(self.name, "update", text),
                "createdAt": moment,
                "updatedAt": moment,
                "archivedAt": None,
                "body": text,
                "health": "onTrack",
                "user": self.ben,
            }
        )
        self._expect_project(project)

    def _expect_document(self, document: Row) -> None:
        project = document["project"]
        teams = project["teams"] if project else [document["team"]]
        readers = self._readers(*(team for team in teams if self._sees("Team", team)))
        self.expected[f"document:{document['id']}"] = Expect(
            document["title"], readers, (document["title"], document["content"])
        )

    def _document(
        self,
        title: str,
        text: str,
        *,
        team: Row | None = None,
        project: Row | None = None,
        personal: bool = False,
        expected: bool = True,
    ) -> Row:
        document = self._row(
            "documents",
            title,
            title=title,
            content=text,
            url=f"https://linear.app/{self.name}/document/{title.lower().replace(' ', '-')}",
            trashed=None,
            generalAccess=None if personal else "edit",
            team=team,
            project=project,
            issue=None,
        )
        if expected and not personal:
            self._expect_document(document)
        return document

    def _touch(self, *rows: Row) -> None:
        for row in rows:
            row["updatedAt"] = millis(self.tick())

    # -- changes -------------------------------------------------------------------------

    def add_item(self, title: str, text: str) -> str:
        return self._expect_issue(self._issue(self.eng, title, text))

    def edit(self) -> None:
        self.first["description"] = self.own("Version two")
        self.guide["content"] = self.own("Turn it on again")
        self._touch(self.first, self.guide)
        self._expect_issue(self.first)
        self._expect_document(self.guide)
        # The documentation does not say that these touch the issue or the project.
        self._comment(self.second, self.own("Done for March"), user=self.olga)
        self._update(self.project, self.own("Fuel is late"))

    def restricts(self) -> str:
        return f"issue:{self.first['id']}"

    def restrict(self) -> str:
        secret = self.own("Gina did it")
        self.first.update(team=self.sec, identifier="SEC-90", description=secret)
        self._touch(self.first)
        self._expect_issue(self.first)
        return secret

    def rename(self) -> None:
        self.first["title"] = self.own("Login is broken")
        self.project["name"] = self.own("Artemis")
        self.guide["title"] = self.own("Handbook")
        self._touch(self.first, self.project, self.guide)
        self._expect_issue(self.first)
        self._expect_project(self.project)
        self._expect_document(self.guide)

    def move(self) -> None:
        self.first.update(team=self.sec, identifier="SEC-90")
        self.fourth.update(team=self.ops, identifier="OPS-91")
        self.project["teams"] = [self.sec]
        self._touch(self.first, self.fourth, self.project)
        self._expect_issue(self.first)
        del self.expected[f"issue:{self.fourth['id']}"]
        self._expect_project(self.project)
        self._expect_document(self.plan)  # it did not change itself

    def delete(self) -> None:
        for kind, row in (
            ("issue", self.second),
            ("project", self.project),
            ("document", self.guide),
        ):
            self._touch(row)
            row.update(trashed=True, archivedAt=row["updatedAt"])
            del self.expected[f"{kind}:{row['id']}"]

    def access_lost(self) -> None:
        self.eng["visibility"] = "private"
        self.sec["members"].remove(self.olga)
        for issue in self.rows["issues"]:
            if issue["team"] is self.sec:
                del self.expected[f"issue:{issue['id']}"]
            elif issue["team"] is self.eng:
                self._expect_issue(issue)
        del self.expected[f"document:{self.guide['id']}"]
        self._expect_project(self.project)
        self._expect_document(self.plan)

    def add_sparse(self) -> None:
        issue = self._issue(self.eng, "Bare", None)
        issue.update(assignee=None, labels=[])
        document = self._document("Blank", "", team=self.eng)
        document["content"] = None

    def add_odd(self) -> None:
        nameless = self._issue(self.eng, "", self.own("without a title"))
        self._comment(nameless, self.own("from a bot"), botActor={"id": None, "name": "Robo"})
        self._comment(nameless, self.own("from nobody"))
        self._issue(self.eng, "Zero \x00 byte", self.own("fine otherwise"))
        strange = self._issue(self.eng, "Strange address", self.own("still readable"))
        strange["url"] = "javascript:alert(1)"

    # -- API -----------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return _error(429, "RATELIMITED", **{"Retry-After": str(seconds)})

    def unauthorized(self) -> Answer:
        return _error(401, "AUTHENTICATION_ERROR")

    def route_name(self, call: Call) -> str:
        """There is one address; the list a query asks for is its name."""
        if super().route_name(call) != "graphql":
            return ""
        return parse(call.json["query"], call.json["variables"])[0].name

    def _sees(self, kind: str, row: Row) -> bool:
        """What Olga can open: public teams and her own."""
        if kind == "Team":
            return row["visibility"] == "public" or self.olga in row["members"]
        if kind == "User":
            return bool(row["active"])  # disabled accounts are left out by default
        if kind == "Issue":
            return self._sees("Team", row["team"])
        if kind == "Project":
            return any(self._sees("Team", team) for team in row["teams"])
        if kind == "Document":
            if row["project"]:
                return self._sees("Project", row["project"])
            return row["team"] is None or self._sees("Team", row["team"])
        return True

    @route("POST", "/graphql")
    def _graphql(self, call: Call) -> Answer:
        body = call.json
        check(isinstance(body, dict), "the body must be JSON")
        check(set(body) <= {"query", "variables", "operationName"}, "an unknown part of the body")
        fields = parse(body["query"], body.get("variables") or {})
        check(len(fields) == 1, "one list at a time, so that faults can name it")

        def cut(
            listing: str, rows: list[Any], limit: int, token: str | None, root: bool
        ) -> tuple[list[Any], str | None]:
            main = root and listing.startswith("/issues ")
            return self.paging.cut(listing, rows, limit=limit, token=token, main=main)

        data, cost = Engine(cut, self._sees).answer(fields, self.rows)
        reset = str(int((self.now + timedelta(hours=1)).timestamp() * 1000))
        headers = {
            "X-Complexity": str(cost),
            "X-RateLimit-Requests-Limit": "5000",
            "X-RateLimit-Requests-Remaining": "4000",
            "X-RateLimit-Requests-Reset": reset,
        }
        return Answer(200, json={"data": data}, headers=headers)


SIMULATION = Linear
