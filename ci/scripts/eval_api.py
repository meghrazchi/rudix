"""HTTP, environment, and output helpers of the CI evaluation bootstrap (stdlib only).

Used by ``ci/scripts/eval_bootstrap.py``. Error messages carry the API's short ``detail``
string only, never a token or a response body.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

USER_AGENT = "rudix-ci/1.0 (eval-bootstrap)"
PAGE_LIMIT = 200
MAX_DETAIL_CHARS = 200


class BootstrapError(Exception):
    """A failure with a message that is safe to print."""


# ---------------------------------------------------------------------------
# Environment and output
# ---------------------------------------------------------------------------


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise BootstrapError(f"Environment variable {name} must be an integer") from None


def _env_bool(name: str) -> bool:
    return _env(name).lower() in {"1", "true", "yes", "on"}


def _token(name: str) -> str:
    """Read a token, tolerating a pasted ``Bearer`` prefix or quotes; never print it."""
    token = _env(name).strip("'\"").strip()
    if token[:7].lower() == "bearer ":
        token = token[7:].strip()
    if token.startswith(("svc_", "rudix_")) or token.count(".") == 2:
        return token
    raise BootstrapError(
        f"{name} is not a Rudix API token. Store the raw token (svc_... or rudix_...) without "
        "a 'Bearer ' prefix or quotes; see docs/14_GITHUB_ACTIONS_CI_CD_PIPELINE.md."
    )


def _info(message: str) -> None:
    print(f"[eval-bootstrap] {message}")


def _warn(message: str) -> None:
    print(f"::warning::[eval-bootstrap] {message}")


def _append(path_var: str, lines: dict[str, str]) -> None:
    target = _env(path_var)
    if not target:
        return
    with open(target, "a", encoding="utf-8") as handle:
        for key, value in lines.items():
            handle.write(f"{key}={value}\n")


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


@dataclass
class ApiError(Exception):
    status: int
    detail: str


def _safe_detail(raw: bytes) -> str:
    """The API's ``detail`` string, shortened; nothing else of the body."""
    try:
        detail = json.loads(raw).get("detail")
    except (ValueError, AttributeError):
        return ""
    if not isinstance(detail, str):
        return ""
    return detail[:MAX_DETAIL_CHARS]


@dataclass
class Api:
    base: str
    token: str = field(repr=False)
    writes: list[str] = field(default_factory=list)

    def call(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        data: bytes | None = None,
        content_type: str = "application/json",
    ) -> Any:
        if body is not None:
            data = json.dumps(body).encode()
        request = urllib.request.Request(
            f"{self.base}{path}",
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": content_type,
                "Accept": "application/json",
                # Cloudflare blocks the default Python-urllib User-Agent (error 1010).
                "User-Agent": USER_AGENT,
            },
        )
        if method != "GET":
            self.writes.append(f"{method} {path.split('?')[0]}")
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise ApiError(exc.code, _safe_detail(exc.read())) from None
        except urllib.error.URLError as exc:
            raise BootstrapError(f"API connection error: {method} {path}: {exc.reason}") from None
        return json.loads(raw) if raw else None

    def pages(self, path: str) -> list[dict[str, Any]]:
        """Every item of a limit/offset list endpoint."""
        items: list[dict[str, Any]] = []
        separator = "&" if "?" in path else "?"
        while True:
            page = self.call("GET", f"{path}{separator}limit={PAGE_LIMIT}&offset={len(items)}")
            batch = page.get("items") or []
            items.extend(batch)
            total = page.get("total")
            if not batch or len(batch) < PAGE_LIMIT or (total is not None and len(items) >= total):
                return items


def _fail(action: str, exc: ApiError) -> BootstrapError:
    hint = ""
    if exc.status in {401, 403}:
        hint = (
            " Check that RUDIX_API_TOKEN has the scopes evaluations:manage and documents:read "
            "(see docs/14_GITHUB_ACTIONS_CI_CD_PIPELINE.md)."
        )
    detail = f": {exc.detail}" if exc.detail else ""
    return BootstrapError(f"{action} failed ({exc.status}){detail}.{hint}")
