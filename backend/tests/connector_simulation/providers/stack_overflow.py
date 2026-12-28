"""One Stack Overflow Internal Business team, read with an administrator's access token.

Written from the OpenAPI description of API v3 (``/v3/swagger.json``) and the support pages.
"""
# ruff: noqa: RUF012

from __future__ import annotations

from typing import Any

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_HOST = "api.stackoverflowteams.com"
_SPEC = f"https://{_HOST}/v3/swagger.json"
_HELP = "https://support.stackenterprise.co/support/solutions/articles/"
_SIZES = ("15", "30", "50", "100")
_LIST = ("page", "pageSize", "sort", "order")
_TEAM = "/v3/teams/{team}"


class PersonalToken(SignInServer):
    """A personal access token: no browser, no refresh, nothing to give back."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.renew()

    def _token(self, number: int) -> str:
        return f"simulated-placeholder.{self.tag}.{number}.end"

    def renew(self) -> None:
        self.generation += 1
        self.access = self._token(self.generation)
        self.active = True

    def end_access(self) -> None:
        self.active = False

    def secrets(self) -> list[str]:
        return [self._token(number) for number in range(1, self.generation + 1)]


class StackOverflow(Service):
    key = "stack_overflow"
    docs = (
        _SPEC,
        f"{_HELP}22000294561-stack-internal-community-api-v3",
        f"{_HELP}22000294520-api-v3-overview",
        f"{_HELP}22000294559",
    )
    api_hosts = frozenset({_HOST})
    pages = 5
    main_route = "questions"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {
        "refresh": "a personal access token has no refresh",
        "move": "a question, article or collection stays in its team",
        "restrict": "API v3 has no view limit on a single published item",
    }

    def __init__(self, name: str) -> None:
        self.sign_in = SignIn(
            docs=(f"{_HELP}22000294561-stack-internal-community-api-v3",),
            authorize_url="",
            token_url="",
            scopes=(),
            refresh_extra=None,
        )
        super().__init__(name)
        # Small pages, so that every list has more than one.
        self.paging.cap = self.page_size
        self.auth: PersonalToken = PersonalToken(name, self.sign_in)
        self.sign_in.keeps["service_account_json"] = self.key_fields()  # type: ignore[assignment]

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        return {
            "address": f"https://stackoverflowteams.com/c/{self.name}",
            "token": wrong or self.auth.access,
        }

    # -- sign-in -----------------------------------------------------------------------

    def knows(self, call: Call) -> bool:
        return call.path.startswith(f"/v3/teams/{self.name}/")

    def is_signed_in(self, call: Call) -> bool:
        return (
            self.auth.active and call.headers.get("authorization") == f"Bearer {self.auth.access}"
        )

    def unauthorized(self) -> Answer:
        return Answer(401, text="Unauthorized")

    def check_call(self, call: Call) -> None:
        check(call.host == _HOST, "an unknown host")
        check(call.headers.get("user-agent"), "a User-Agent is asked for")

    def rate_limited(self, seconds: int) -> Answer:
        headers = {
            "x-token-bucket-calls-left": "0",
            "x-token-bucket-seconds-until-next-refill": str(seconds),
        }
        return Answer(429, headers=headers, json={})

    # -- data ------------------------------------------------------------------------

    def seed(self) -> None:
        self.people = [self._user(1, "admin"), self._user(2, "vera"), self._user(3, "olga")]
        self.questions: list[dict[str, Any]] = []
        self.answers: dict[int, list[dict[str, Any]]] = {}
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.articles: list[dict[str, Any]] = []
        self.collections: list[dict[str, Any]] = []
        self.broken: set[int] = set()
        self.seeded = False
        self.first = self._question(self.own("How to deploy"), self.own("Which command"))
        self.second = self._question(self.own("Who holds the keys"), self.own("Asking again"))
        self._question(self.own("Old build"), self.own("It fails"))
        self.handbook = self._article(self.own("Handbook"), self.own("Be kind"))
        self._article("Unfinished", "a draft", state="draft")
        self.shelf = self._collection(self.own("Start here"), self.own("For newcomers"))
        self.seeded = True

    def _user(self, number: int, name: str) -> dict[str, Any]:
        return {"id": number, "name": name, "email": self.person(name), "role": "member"}

    def _time(self) -> str:
        return iso(self.tick() if getattr(self, "seeded", False) else self.early())

    def _everyone(self) -> frozenset[str]:
        return frozenset(user["email"] for user in self.people)

    def _expect(self, item_id: str, title: str, *text: str) -> None:
        self.expected[item_id] = Expect(title, self._everyone(), text)

    def _owner(self) -> dict[str, Any]:
        return {"id": 2, "name": "Vera", "role": "member"}

    def _post(self, number: int, title: str, text: str) -> dict[str, Any]:
        now = self._time()
        return {
            "id": number,
            "title": title,
            "body": f"<p>{text}</p>",
            "tags": [{"id": 1, "name": "ops"}],
            "owner": self._owner(),
            "creationDate": now,
            "lastActivityDate": now,
            "score": 1,
            "commentCount": 0,
            "webUrl": f"https://stackoverflowteams.com/c/{self.name}/posts/{number}",
            "isDeleted": False,
        }

    def _comment(self, key: str, text: str) -> None:
        rows = self.comments.setdefault(key, [])
        rows.append(
            {
                "id": 9000 + len(rows),
                "body": text,
                "ownerDisplayName": "Olga",
                "creationDate": self._time(),
                "score": 0,
            }
        )

    def _question(self, title: str, text: str) -> str:
        number = 100 + len(self.questions)
        row = self._post(number, title, text)
        row.update(answerCount=1, isAnswered=True, commentCount=1)
        self.questions.append(row)
        said = self.own(f"Answer {number}")
        self.answers[number] = [self._answer(number * 10, said, accepted=True)]
        self._comment(f"q{number}", self.own("comment on it"))
        item_id = f"question:{number}"
        self._expect(item_id, title, text, said, "Accepted answer by Vera", "comment on it")
        return item_id

    def _answer(self, number: int, text: str, *, accepted: bool) -> dict[str, Any]:
        now = self._time()
        return {
            "id": number,
            "body": f"<p>{text}</p>",
            "score": 3,
            "isAccepted": accepted,
            "isDeleted": False,
            "commentCount": 0,
            "owner": self._owner(),
            "creationDate": now,
        }

    def _article(self, title: str, text: str, *, state: str = "published") -> str:
        number = 500 + len(self.articles)
        row = self._post(number, title, text)
        row.update(state=state, type="knowledgeArticle")
        self.articles.append(row)
        if state == "published":
            self._expect(f"article:{number}", title, text)
        return f"article:{number}"

    def _collection(self, title: str, text: str) -> str:
        number = 800 + len(self.collections)
        row = {
            "id": number,
            "title": title,
            "description": text,
            "owner": self._owner(),
            "creationDate": self._time(),
            "isDeleted": False,
            "content": [{"id": 500, "type": "article", "title": self.own("Handbook")}],
        }
        self.collections.append(row)
        self._expect(f"collection:{number}", title, text)
        return f"collection:{number}"

    @staticmethod
    def _find(rows: list[dict[str, Any]], item_id: str) -> dict[str, Any]:
        number = int(item_id.rpartition(":")[2])
        return next(row for row in rows if row["id"] == number)

    def add_item(self, title: str, text: str) -> str:
        return self._question(title, text)

    def edit(self) -> None:
        said = self.own("Use the green button")
        row = self._find(self.questions, self.first)
        self.answers[row["id"]].append(self._answer(row["id"] * 10 + 1, said, accepted=False))
        row.update(answerCount=2, lastActivityDate=self._time())
        want = self.expected[self.first]
        self.expected[self.first] = Expect(want.title, want.readers, (*want.text, said))
        article = self._find(self.articles, self.handbook)
        article.update(body=f"<p>{self.own('Be very kind')}</p>", lastActivityDate=self._time())
        self._expect(self.handbook, article["title"], self.own("Be very kind"))
        shelf = self._find(self.collections, self.shelf)
        shelf["description"] = self.own("For everybody new")
        self._expect(self.shelf, shelf["title"], self.own("For everybody new"))

    def rename(self) -> None:
        for item_id, rows in ((self.first, self.questions), (self.handbook, self.articles)):
            self._find(rows, item_id).update(
                title=self.own("Another name"), lastActivityDate=self._time()
            )
            self._expect(item_id, self.own("Another name"), self.own("Another name"))

    def delete(self) -> None:
        self.questions.remove(self._find(self.questions, self.second))
        self.articles.remove(self._find(self.articles, self.handbook))
        del self.expected[self.second], self.expected[self.handbook]

    def access_lost(self) -> None:
        """A person leaves the team."""
        self.people = [user for user in self.people if user["name"] != "olga"]
        for item_id, want in self.expected.items():
            self.expected[item_id] = Expect(want.title, self._everyone(), want.text)

    def add_sparse(self) -> None:
        number = 100 + len(self.questions)
        self.questions.append({"id": number, "title": "", "body": f"<p>{self.own('bare')}</p>"})
        self.answers[number] = []
        self.comments[f"q{number}"] = []
        self._expect(f"question:{number}", f"Question {number}", self.own("bare"))

    def add_odd(self) -> None:
        odd = self._find(self.questions, self._question(self.own("Odd"), self.own("readable")))
        odd["body"] = f"<p>{self.own('readable')}<script>bad()</script></b><pre>  x = 1</pre>&nbsp;"
        number = int(self._question(self.own("Broken"), "cannot be read").partition(":")[2])
        self.broken.add(number)
        self.expected[f"question:{number}"] = Expect(self.own("Broken"), self._everyone())

    # -- API ---------------------------------------------------------------------------

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"status": 404, "title": "Not Found"})

    def _page(self, call: Call, rows: list[Any], *, main: bool = False) -> Answer:
        number = int(call.query.get("page", "1"))
        check(number >= 1, "page starts at 1")
        check(call.query.get("pageSize", "30") in _SIZES, "pageSize is 15, 30, 50 or 100")
        if "sort" in call.query:
            check(call.query["sort"] in ("activity", "creation", "score"), "an unknown sort")
            check(call.query.get("order") in ("asc", "desc"), "an unknown order")
        size = min(int(call.query.get("pageSize", "30")), self.paging.cap)
        start = (number - 1) * size
        shown = rows[start : start + size]
        total = -(-len(rows) // size)
        quirk = self.paging.quirk if main else ""
        if quirk == "endless":
            self.paging.quirk_used = True
            shown = shown or rows[:size]
            total = number + 1
        elif quirk == "empty_page" and not self.paging.quirk_used:
            # An empty page with a next one; everything moves one page back.
            self.paging.quirk_used = True
            self.shift = size
            shown, total = [], total + 1
        elif quirk == "repeated_item" and not self.paging.quirk_used and len(rows) > size:
            self.paging.quirk_used = True
            self.shift = 1
        if main and number > 1 and getattr(self, "shift", 0):
            shown = rows[max(0, start - self.shift) :][:size]
            total = -(-(len(rows) + self.shift) // size)
        body = {"totalCount": len(rows), "pageSize": size, "page": number, "totalPages": total}
        return Answer(200, json={**body, "items": shown})

    def _one(self, rows: list[dict[str, Any]], number: str) -> Answer:
        found = [row for row in rows if str(row["id"]) == number]
        return Answer(200, json=found[0]) if found else self._missing()

    @route("GET", f"{_TEAM}/users/me")
    def _me(self, call: Call, team: str) -> Answer:
        return Answer(200, json=self.people[0])

    @route("GET", f"{_TEAM}/users", optional=_LIST)
    def _users(self, call: Call, team: str) -> Answer:
        return self._page(call, self.people)

    @route("GET", f"{_TEAM}/questions", optional=_LIST)
    def _questions(self, call: Call, team: str) -> Answer:
        return self._page(call, self.questions, main=True)

    @route("GET", f"{_TEAM}/questions/{{number}}")
    def _question_one(self, call: Call, team: str, number: str) -> Answer:
        return self._missing() if int(number) in self.broken else self._one(self.questions, number)

    @route("GET", f"{_TEAM}/questions/{{number}}/answers", optional=_LIST)
    def _answers(self, call: Call, team: str, number: str) -> Answer:
        if int(number) in self.broken:
            return self._missing()
        return self._page(call, self.answers[int(number)])

    @route("GET", f"{_TEAM}/questions/{{number}}/comments")
    def _question_comments(self, call: Call, team: str, number: str) -> Answer:
        return Answer(200, json=self.comments.get(f"q{number}", []))

    @route("GET", f"{_TEAM}/questions/{{number}}/answers/{{answer}}/comments")
    def _answer_comments(self, call: Call, team: str, number: str, answer: str) -> Answer:
        return Answer(200, json=self.comments.get(f"a{answer}", []))

    @route("GET", f"{_TEAM}/articles", optional=_LIST)
    def _articles(self, call: Call, team: str) -> Answer:
        # Only published articles are listed when no state is asked for.
        return self._page(call, [row for row in self.articles if row["state"] == "published"])

    @route("GET", f"{_TEAM}/articles/{{number}}")
    def _article_one(self, call: Call, team: str, number: str) -> Answer:
        return self._one(self.articles, number)

    @route("GET", f"{_TEAM}/articles/{{number}}/comments")
    def _article_comments(self, call: Call, team: str, number: str) -> Answer:
        return Answer(200, json=self.comments.get(f"b{number}", []))

    @route("GET", f"{_TEAM}/collections", optional=_LIST)
    def _collections(self, call: Call, team: str) -> Answer:
        rows = [{k: v for k, v in row.items() if k != "content"} for row in self.collections]
        return self._page(call, rows)

    @route("GET", f"{_TEAM}/collections/{{number}}")
    def _collection_one(self, call: Call, team: str, number: str) -> Answer:
        return self._one(self.collections, number)


SIMULATION = StackOverflow
