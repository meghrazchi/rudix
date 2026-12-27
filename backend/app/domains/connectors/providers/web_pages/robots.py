"""Pure functions: robots.txt as RFC 9309 describes it, and ``X-Robots-Tag`` and robots meta tags."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.domains.connectors.providers.web_pages.addresses import escaped, path_of
from app.domains.connectors.providers.web_pages.client import ROBOT

# RFC 9309, 2.5: at least 500 kibibytes.
MAX_ROBOTS_BYTES = 512 * 1024
_ROBOT = ROBOT.lower()
# Of ``Crawl-delay``, which many sites use although the standard does not have it.
MAX_DELAY = 30.0
_MAX_RULES = 5000
_AGENT_PREFIX = re.compile(r"\s*([a-z_-]+)\s*:(.*)", re.DOTALL)
_WITH_VALUE = frozenset(
    {"unavailable_after", "max-snippet", "max-image-preview", "max-video-preview"}
)


@dataclass(frozen=True)
class RobotsRules:
    # (path pattern, allowed)
    rules: tuple[tuple[str, bool], ...] = ()
    delay: float = 0.0
    sitemaps: tuple[str, ...] = ()

    def allows(self, address: str) -> bool:
        """The longest matching pattern decides; at the same length, the one that allows."""
        # A star or dollar sign of the address itself is written as an escape in a pattern.
        path = path_of(address).replace("*", "%2A").replace("$", "%24")
        found = [(len(pattern), ok) for pattern, ok in self.rules if _matches(pattern, path)]
        return max(found, default=(0, True))[1]


@dataclass
class _Group:
    agents: set[str] = field(default_factory=set)
    rules: list[tuple[str, bool]] = field(default_factory=list)
    delay: float = 0.0
    closed: bool = False


def parse_robots(body: bytes) -> RobotsRules:
    """Lines that are not understood are passed over, as the standard asks."""
    groups = [_Group()]
    sitemaps: list[str] = []
    for line in body.decode("utf-8-sig", "replace").splitlines():
        name, colon, value = line.partition("#")[0].partition(":")
        name, value = name.strip().lower(), value.strip()
        if not colon or not value:
            # An empty rule forbids nothing, but it ends the list of names before it.
            groups[-1].closed |= name in ("allow", "disallow")
        elif name == "sitemap":
            sitemaps.append(value)
        elif name == "user-agent":
            if groups[-1].closed:
                groups.append(_Group())
            groups[-1].agents.add(re.split(r"[/\s]", value.lower())[0])
        elif name in ("allow", "disallow"):
            groups[-1].closed = True
            groups[-1].rules.append((_pattern(value), name == "allow"))
        elif name == "crawl-delay":
            groups[-1].closed = True
            groups[-1].delay = _seconds(value)
    ours = [group for group in groups if _ROBOT in group.agents]
    ours = ours or [group for group in groups if "*" in group.agents]
    rules = tuple(dict.fromkeys(rule for group in ours for rule in group.rules))
    if len(rules) > _MAX_RULES:
        # Too many to check for every page, and leaving some out could open a closed page.
        rules = (("/", False),)
    return RobotsRules(rules, max((group.delay for group in ours), default=0.0), tuple(sitemaps))


def _pattern(value: str) -> str:
    anchored = value.endswith("$")
    text = escaped(value.removesuffix("$"), also_safe="?").replace("$", "%24")
    return re.sub(r"\*+", "*", text) + ("$" if anchored else "")


def _matches(pattern: str, path: str) -> bool:
    """Without a regular expression, so that no pattern can make this slow."""
    anchored = pattern.endswith("$")
    first, *others = pattern.removesuffix("$").split("*")
    if not path.startswith(first):
        return False
    place = len(first)
    if not others:
        return not anchored or place == len(path)
    last = others.pop()
    for part in others:
        place = path.find(part, place)
        if place < 0:
            return False
        place += len(part)
    if anchored:
        return len(path) - len(last) >= place and path.endswith(last)
    return path.find(last, place) >= 0


def _seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        return 0.0
    return min(seconds, MAX_DELAY) if seconds > 0 else 0.0


def page_rules(headers: Iterable[str], metas: Iterable[str]) -> frozenset[str]:
    """What the page itself asks of robots: ``noindex``, ``nofollow``. ``metas`` are the contents
    of the robots meta tags that concern Rudix."""
    found: set[str] = set()
    for line in headers:
        for_us = True
        for word in line.lower().split(","):
            prefix = _AGENT_PREFIX.fullmatch(word)
            if prefix and prefix[1] not in _WITH_VALUE:
                # ``otherbot: noindex, nofollow``: the name holds until the next one.
                for_us, word = prefix[1] == _ROBOT, prefix[2]
            if for_us:
                found.add(word.strip())
    for content in metas:
        found.update(word.strip() for word in content.lower().split(","))
    if "none" in found:
        found |= {"noindex", "nofollow"}
    return frozenset(found & {"noindex", "nofollow"})
