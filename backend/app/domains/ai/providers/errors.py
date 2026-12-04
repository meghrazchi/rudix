from __future__ import annotations


class ProviderError(Exception):
    """Base class for all AI provider errors."""


class ProviderUnavailableError(ProviderError):
    """Provider is unreachable or returned a 5xx error."""


class ProviderTimeoutError(ProviderError):
    """Provider did not respond within the configured timeout."""


class UnsupportedCapabilityError(ProviderError):
    """Provider or model does not support the requested capability."""


class InvalidProviderResponseError(ProviderError):
    """Provider returned a response that cannot be parsed or used."""


class ProviderQuotaExceededError(ProviderError):
    """Request was rejected because a rate limit or quota was hit.

    ``retry_after_seconds`` is the provider's ``Retry-After`` when it sent one (R06-06);
    embedding batches then pause together for that long.
    """

    def __init__(self, *args: object, retry_after_seconds: float | None = None) -> None:
        super().__init__(*args)
        self.retry_after_seconds = retry_after_seconds


def retry_after_from_headers(headers: object) -> float | None:
    """Seconds from ``retry-after-ms`` or ``retry-after`` (numeric form only)."""
    get = getattr(headers, "get", None)
    if not callable(get):
        return None
    for name, scale in (("retry-after-ms", 0.001), ("retry-after", 1.0)):
        raw = get(name)
        if raw is None:
            continue
        try:
            value = float(str(raw).strip()) * scale
        except ValueError:
            continue
        if value >= 0:
            return value
    return None


class ProviderPolicyBlockedError(ProviderError):
    """Request was blocked by provider content policy."""


class ProviderAuthenticationError(ProviderPolicyBlockedError):
    """The provider rejected the API key (R11-05). The credential that made the call should
    be marked ``invalid``; ``credential_invalid`` says so to callers that hold it."""

    credential_invalid = True


class ProviderContentFilterError(ProviderPolicyBlockedError):
    """The model declined to answer (a safety refusal or content filter, R11-05)."""


class ProviderContextLengthError(ProviderError):
    """The request does not fit the model's context window (R11-05); retrying the same
    request cannot succeed."""


class ProviderOverloadedError(ProviderUnavailableError):
    """The provider is temporarily overloaded (Anthropic 529, R11-05). Transient: it counts
    towards the circuit breaker and is retried; ``retry_after_seconds`` is the provider's
    ``Retry-After`` when it sent one."""

    def __init__(self, *args: object, retry_after_seconds: float | None = None) -> None:
        super().__init__(*args)
        self.retry_after_seconds = retry_after_seconds


class ProviderInternalError(ProviderError):
    """Provider reported an internal error."""


class CloudFallbackDisabledError(ProviderError):
    """Fallback to a cloud provider is disabled by org governance policy."""


class ProviderNotAllowedError(ProviderError):
    """The requested provider is not in the org's allowed-provider list."""


class ModelProfileNotAllowedError(ProviderError):
    """The resolved model profile is blocked by org governance policy."""


class ProviderNotConfiguredError(ProviderError):
    """No usable key for the provider in this organization (R11-07).

    The message is always ``provider_not_configured`` and names no provider, key, or
    organization; ``reason`` (``no_credential``, ``credential_invalid``,
    ``credential_unavailable``) is for logs and metrics only.
    """

    code = "provider_not_configured"

    def __init__(self, reason: str = "no_credential") -> None:
        super().__init__(self.code)
        self.reason = reason


class ProviderContextMismatchError(ProviderError):
    """A provider bound to one organization was called inside another organization's
    tenant context (R11-07). Never resolves a key; the call is refused."""

    def __init__(self) -> None:
        super().__init__("provider_context_mismatch")
