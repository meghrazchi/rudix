"""The validated ``config`` of each content detector kind (R19-05)."""

from __future__ import annotations

from time import monotonic
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
)

from app.core.config import settings
from app.domains.ai_security.content.keywords import find_keywords, tokenize
from app.domains.ai_security.content.safe_regex import (
    PatternError,
    PatternTimeoutError,
    check_pattern,
    find_matches,
)
from app.domains.ai_security.errors import AiSecurityError
from app.models.ai_content import ContentDetectorKind

MIN_TOPIC_EXAMPLES = 3
MAX_TOPIC_EXAMPLES = 20

_Sample = Annotated[str, StringConstraints(min_length=1, max_length=2000)]
_Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]
_Passage = Annotated[str, StringConstraints(strip_whitespace=True, min_length=20, max_length=2000)]


class _Config(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BuiltinPiiConfig(_Config):
    """The five patterns of ``dlp_service``; nothing to configure."""


class RegexConfig(_Config):
    pattern: str = Field(min_length=1, max_length=2000)
    ignore_case: bool = False
    # Texts the pattern has to find, and texts it must not find.
    positive_examples: list[_Sample] = Field(min_length=1, max_length=20)
    negative_examples: list[_Sample] = Field(min_length=1, max_length=20)


class KeywordsConfig(_Config):
    terms: list[_Term] = Field(min_length=1, max_length=200)
    # Fewer hits than this in a text are no finding.
    min_count: int = Field(default=1, ge=1, le=1000)
    # A hit counts only when a different term stands within this many words.
    within_words: int | None = Field(default=None, ge=1, le=200)

    @field_validator("terms")
    @classmethod
    def _words(cls, terms: list[str]) -> list[str]:
        if any(not tokenize(term) for term in terms):
            raise ValueError("every term needs at least one letter or digit")
        return list(dict.fromkeys(terms))


class TopicConfig(_Config):
    description: _Passage
    examples: list[_Passage] = Field(min_length=MIN_TOPIC_EXAMPLES, max_length=MAX_TOPIC_EXAMPLES)


CONFIGS: dict[ContentDetectorKind, type[_Config]] = {
    ContentDetectorKind.builtin_pii: BuiltinPiiConfig,
    ContentDetectorKind.regex: RegexConfig,
    ContentDetectorKind.keywords: KeywordsConfig,
    ContentDetectorKind.topic: TopicConfig,
}


def _refuse(code: str, message: str) -> AiSecurityError:
    return AiSecurityError(code, message)


def _check_regex(config: RegexConfig) -> None:
    """Compile the pattern and run it on its samples, all within one time budget. The errors
    name the sample by number; neither the pattern nor a sample is repeated."""
    deadline = monotonic() + settings.ai_security_regex_check_timeout_ms / 1000
    try:
        check_pattern(config.pattern)
        for expected, samples in (
            (True, config.positive_examples),
            (False, config.negative_examples),
        ):
            for number, sample in enumerate(samples, start=1):
                found = find_matches(
                    config.pattern,
                    sample,
                    ignore_case=config.ignore_case,
                    budget_ms=min(
                        settings.ai_security_regex_timeout_ms,
                        int((deadline - monotonic()) * 1000),
                    ),
                    max_matches=1,
                )
                if bool(found) is not expected:
                    label = "positive" if expected else "negative"
                    verb = "does not match" if expected else "matches"
                    raise _refuse(
                        "pattern_test_failed", f"The pattern {verb} {label} example {number}"
                    )
    except PatternError as exc:
        raise _refuse("invalid_pattern", str(exc)) from None
    except PatternTimeoutError:
        raise _refuse(
            "pattern_too_slow", "The pattern exceeds the time limit on its examples"
        ) from None


def checked_config(kind: ContentDetectorKind, raw: dict[str, object]) -> dict[str, object]:
    """``raw`` in canonical form; refuses an invalid one without repeating its values.

    A pattern runs on its samples for up to ``AI_SECURITY_REGEX_CHECK_TIMEOUT_MS``: call it in a
    thread, and with no row lock held.
    """
    try:
        config = CONFIGS[kind].model_validate(raw)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors(include_input=False, include_url=False)[:5]
        )
        raise _refuse("invalid_config", f"Invalid detector configuration: {details}") from None
    if isinstance(config, RegexConfig):
        _check_regex(config)
    if isinstance(config, KeywordsConfig):
        # The same code path as a scan, so a list that cannot be compiled is refused here.
        find_keywords(tuple(config.terms), "", within_words=config.within_words)
    return config.model_dump(mode="json")
