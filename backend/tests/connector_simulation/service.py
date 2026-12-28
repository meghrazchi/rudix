"""Base of a simulated service: one customer's account at one provider."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, ClassVar

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.wire import Answer, Call, check, dispatch, routes_of


class Arrives(StrEnum):
    """When a change at the provider reaches Rudix."""

    next = "next sync"
    second = "second sync"
    full = "next full pass"


CHANGES = ("edit", "new", "rename", "move", "delete", "access_lost")
PUBLIC = "public"
UNKNOWN = "unknown"
NOT_REPORTED = "not reported"
Readers = frozenset[str] | str


@dataclass(frozen=True)
class Expect:
    """What Rudix must hold about one item."""

    title: str
    # People by address (groups resolved), or PUBLIC, UNKNOWN, NOT_REPORTED.
    readers: Readers
    # Parts of the document, or its exact bytes; neither for a folder.
    text: tuple[str, ...] = ()
    content: bytes | None = None

    @property
    def has_document(self) -> bool:
        return bool(self.text) or self.content is not None


class Paging:
    """Hands out paging tokens and accepts only those."""

    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.cap = 1000
        self.handed: dict[str, tuple[str, int]] = {}
        # "endless", "empty_page", or "repeated_item", applied to the main list.
        self.quirk = ""
        self.quirk_used = False

    def cut(
        self, listing: str, rows: list[Any], *, limit: int, token: str | None, main: bool = False
    ) -> tuple[list[Any], str | None]:
        """The rows behind ``token`` and the token of the page after them."""
        start = 0
        if token:
            check(self.handed.get(token, ("",))[0] == listing, "a paging token nobody handed out")
            start = self.handed[token][1]
        end = min(start + min(limit, self.cap), len(rows))
        quirk = self.quirk if main else ""
        if quirk == "endless":
            self.quirk_used = True
            same = token or self._hand_out(listing, start)
            return rows[start:end], same
        if quirk == "empty_page" and not self.quirk_used:
            self.quirk_used = True
            return [], self._hand_out(listing, start)
        following = end
        if quirk == "repeated_item" and not self.quirk_used and 0 < end < len(rows):
            self.quirk_used = True
            following = end - 1
        return rows[start:end], self._hand_out(listing, following) if end < len(rows) else None

    def _hand_out(self, listing: str, offset: int) -> str:
        token = f"page.{self.tag}.{len(self.handed) + 1}=="
        self.handed[token] = (listing, offset)
        return token

    def numbered(
        self, listing: str, rows: list[Any], *, limit: int, start: int, main: bool = False
    ) -> tuple[list[Any], bool]:
        """Like ``cut`` for services that page by offset; ``start`` must have been announced."""
        announced = f"offset:{listing}"
        check(
            start == 0 or self.handed.get(f"{announced}:{start}") is not None,
            f"position {start} was not announced",
        )
        end = min(start + min(limit, self.cap), len(rows))
        more = end < len(rows)
        if main and self.quirk == "endless":
            self.quirk_used = True
            more = True
            self.handed[f"{announced}:{end}"] = (listing, end)
            return rows[: end - start or 1], True
        if more:
            self.handed[f"{announced}:{end}"] = (listing, end)
        return rows[start:end], more


class Service(ABC):
    """Subclasses add the documented routes, the data, and what Rudix must end up with."""

    key: ClassVar[str]
    # The pages of the official documentation the simulation was written from.
    docs: ClassVar[tuple[str, ...]]
    sign_in: ClassVar[SignIn]
    # Hosts that may see the token, and hosts that serve files without it.
    api_hosts: ClassVar[frozenset[str]]
    file_hosts: ClassVar[frozenset[str]] = frozenset()
    key_in_address: ClassVar[bool] = False
    # Asked for instead of the usual scopes, as with an option of the setup page.
    requested_scopes: ClassVar[list[str] | None] = None
    # Settings asked before the sign-in (a customer's address), and after it.
    connect: ClassVar[dict[str, Any]] = {}
    settings: dict[str, Any] = {}  # noqa: RUF012 - ``seed`` may set its own
    page_size: ClassVar[int] = 2
    # Pages of the first full sync; every one of them is a place to stop and go on.
    pages: ClassVar[int]
    # Name of the route that lists items; faults and paging tricks hit it.
    main_route: ClassVar[str]
    arrives: ClassVar[dict[str, Arrives]]
    # Scenario -> why the provider or the connector has no such thing.
    unsupported: ClassVar[dict[str, str]] = {}
    title_limit: ClassVar[int] = 1024
    # The connector asks for the readers again when it reads the text: ``restrict`` is written.
    narrows: ClassVar[bool] = False
    # Refusals in a row after which the connector waits.
    refusals: ClassVar[int] = 1
    # What the answer to a limit of half an hour makes the connector wait.
    long_wait: ClassVar[int] = 1800

    def __init__(self, name: str) -> None:
        self.name = name
        self.auth = SignInServer(name, self.sign_in)
        self.paging = Paging(name)
        self.expected: dict[str, Expect] = {}
        self.now = datetime.now(UTC).replace(microsecond=0) - timedelta(days=2)
        self._routes = routes_of(self)
        self.seed()

    # -- what the pretend internet asks ----------------------------------------------

    def serves(self, call: Call) -> bool:
        return (
            call.host in self.api_hosts | self.file_hosts
            or self.auth.is_token_call(call)
            or self.auth.is_revoke_call(call)
        )

    def knows(self, call: Call) -> bool:
        return self.auth.knows(call) or f".{self.name}." in call.everything()

    def may_get_token(self, call: Call) -> bool:
        return call.host not in self.file_hosts

    def secrets(self) -> Iterable[str]:
        return self.auth.secrets()

    def answer(self, call: Call) -> Answer:
        if self.auth.is_token_call(call):
            return self.auth.token(call)
        if self.auth.is_revoke_call(call):
            return self.auth.revoke(call)
        if call.host not in self.file_hosts and not self.is_signed_in(call):
            return self.unauthorized()
        self.check_call(call)
        return dispatch(self._routes, call)

    def route_name(self, call: Call) -> str:
        for entry, _ in self._routes:
            if entry.method == call.method and entry.pattern.fullmatch(call.path):
                if entry.host in (None, call.host) and entry.query <= set(call.query):
                    return entry.name
        return ""

    # -- a key instead of the browser ----------------------------------------------------

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        """What the admin types in, or the same with ``wrong`` as the secret."""
        raise NotImplementedError

    # -- the provider's own forms --------------------------------------------------------

    def is_signed_in(self, call: Call) -> bool:
        return call.headers.get("authorization") == f"Bearer {self.auth.access}"

    def check_call(self, call: Call) -> None:
        """Rules for every call, such as a version header."""
        check(call.host in self.api_hosts | self.file_hosts, "an unknown host")

    def unauthorized(self) -> Answer:
        return Answer(401, json={"message": "simulated: token expired or revoked"})

    @abstractmethod
    def rate_limited(self, seconds: int) -> Answer:
        """The provider's documented answer when calls must wait."""

    # -- the account ---------------------------------------------------------------------

    @abstractmethod
    def seed(self) -> None:
        """Data for a first sync of ``pages`` pages, and ``expected``."""

    @abstractmethod
    def add_item(self, title: str, text: str) -> str:
        """A new item inside what is synced; returns its id in Rudix."""

    def edit(self) -> None:
        raise NotImplementedError

    def new(self) -> None:
        self.add_item(self.own("Arrived later"), self.own("written after the first sync"))

    def rename(self) -> None:
        raise NotImplementedError

    def move(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def delete(self) -> None: ...

    def access_lost(self) -> None:
        raise NotImplementedError

    def open_up(self) -> None:  # noqa: B027
        """What ``restrict`` needs beforehand."""

    def restricts(self) -> str:
        """The item of ``restrict``; ``edit`` changes it too."""
        raise NotImplementedError

    def restrict(self) -> str:
        """It gets a secret text and fewer readers at once; returns the text."""
        raise NotImplementedError

    def add_sparse(self) -> None:
        """An item without any optional field."""
        raise NotImplementedError

    def add_odd(self) -> None:
        """Items that cannot be read, are too large, or have a strange form."""
        raise NotImplementedError

    # -- helpers ----------------------------------------------------------------------------

    def own(self, text: str) -> str:
        """``text`` with this customer's mark, to notice it at another customer."""
        return f"{text} {self.name}"

    def person(self, name: str) -> str:
        return f"{name}@{self.name}.example.test"

    def tick(self) -> datetime:
        """The time of the next event at the provider: now, and later than the last one."""
        self.now = max(self.now + timedelta(seconds=1), datetime.now(UTC).replace(microsecond=0))
        return self.now

    def early(self) -> datetime:
        """A time before the first sync."""
        self.now += timedelta(minutes=1)
        return self.now


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def millis(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
