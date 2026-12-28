"""A strict sign-in server: it knows its codes and tokens and refuses everything else.

What a provider expects is written down in ``SignIn`` from the provider's documentation, not
taken from the connector's registration, so a mistake in the registration fails here.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Callable
from dataclasses import KW_ONLY, dataclass, field
from typing import Any, Literal
from urllib.parse import parse_qsl, urlsplit

from tests.connector_simulation.wire import Answer, Call, check

CLIENT_ID = "simulated-client"
CLIENT_SECRET = "simulated-placeholder"
REDIRECT_URI = "https://rudix.example.test/connectors/callback"
_BASIC = "Basic " + base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()


@dataclass(frozen=True)
class Revoke:
    method: str
    url: str
    # Where the token is: the RFC 7009 form, the bearer header, JSON with basic auth, a form
    # with basic auth, the fields of the RFC 7009 form as JSON, or JSON with accessToken.
    style: Literal["form", "bearer", "basic_json", "basic_form", "json", "access_json"]
    _: KW_ONLY
    # Name of the token in the JSON body.
    json_field: str = "access_token"
    # Tokens given back on disconnect: "access", "refresh".
    gives_back: tuple[str, ...] = ("refresh", "access")
    # The documented JSON answer, if there is one.
    answer: dict[str, Any] | None = None


@dataclass(frozen=True)
class SignIn:
    """What the provider's documentation says about its authorization code flow."""

    docs: tuple[str, ...]
    authorize_url: str
    token_url: str
    scopes: tuple[str, ...]
    scope_separator: str = " "
    # Parameters of the sign-in address besides the standard ones.
    authorize_extra: dict[str, str] = field(default_factory=dict)
    pkce: bool = False
    client_auth: Literal["body", "basic"] = "body"
    # How the documentation sends the fields; the other one is refused.
    body: Literal["form", "json"] = "form"
    # Headers it asks for besides those of HTTP.
    headers: dict[str, str] = field(default_factory=dict)
    # Exact fields of the two requests, besides grant_type, code, redirect_uri, and client auth.
    exchange_extra: tuple[str, ...] = ()
    # None: the provider hands out no refresh token.
    refresh_extra: tuple[str, ...] | None = ()
    # A refresh token works once.
    rotates: bool = False
    # The answer to a refresh leaves an unchanged refresh token out.
    omits_refresh: bool = False
    expires_in: int | None = 3600
    revoke: Revoke | None = None
    # Fields of the token answer besides the tokens.
    answer: Callable[[], dict[str, Any]] = dict
    # What the credential must hold after sign-in.
    keeps: dict[str, str] = field(default_factory=dict)
    # A pending code is refused with HTTP 200 and an ``error`` field.
    errors_with_200: bool = False


class SignInServer:
    def __init__(self, tag: str, spec: SignIn) -> None:
        self.tag = tag
        self.spec = spec
        self.generation = 0
        self.access = ""
        self.refresh = ""
        self.used_refresh: list[str] = []
        self.revoked: list[str] = []
        self.code = ""
        self.challenge = ""
        self.state = ""
        self.refreshes = 0
        self.refuse_refresh = False
        self.lifetime = spec.expires_in

    def secrets(self) -> list[str]:
        older = [f"access-{self.tag}-{n}-end" for n in range(1, self.generation + 1)]
        return [*older, *self.used_refresh, *([self.refresh] if self.refresh else [])]

    def knows(self, call: Call) -> bool:
        text = call.everything()
        return f"-{self.tag}-" in text

    # -- the browser -------------------------------------------------------------

    def approve(self, address: str) -> tuple[str, str]:
        """The person agrees; returns the state and code of the callback."""
        parts = urlsplit(address)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        expected = {
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "scope": self.spec.scope_separator.join(self.spec.scopes),
            **self.spec.authorize_extra,
        }
        state = query.pop("state", "")
        check(len(state) >= 32, "the state is missing or easy to guess")
        if self.spec.pkce:
            self.challenge = query.pop("code_challenge", "")
            check(query.pop("code_challenge_method", "") == "S256", "PKCE must use S256")
            check(len(self.challenge) == 43, "the PKCE challenge is missing")
        if not self.spec.scopes:
            query.pop("scope", None)
            expected.pop("scope")
        here = f"{parts.scheme}://{parts.netloc}{parts.path}"
        check(here == self.spec.authorize_url, f"sign-in opens {here}")
        check(query == expected, f"sign-in parameters {query} instead of {expected}")
        self.state = state
        self.refuse_refresh = False
        if self.refresh:
            self.used_refresh.append(self.refresh)
            self.refresh = ""
        self.code = f"code-{self.tag}-end"
        return state, self.code

    # -- the token endpoint --------------------------------------------------------

    def is_token_call(self, call: Call) -> bool:
        return self._address(call) == self.spec.token_url

    def is_revoke_call(self, call: Call) -> bool:
        revoke = self.spec.revoke
        return revoke is not None and self._address(call) == revoke.url

    @staticmethod
    def _address(call: Call) -> str:
        return str(call.request.url.copy_with(query=None))

    def token(self, call: Call) -> Answer:
        check(call.method == "POST", "the token endpoint takes POST only")
        check(not call.query, "sign-in values belong in the body")
        self._check_headers(call)
        check(bool(call.json) == (self.spec.body == "json"), f"the body must be {self.spec.body}")
        fields = dict(call.json if self.spec.body == "json" else call.form)
        if self.spec.client_auth == "basic":
            check(call.headers.get("authorization") == _BASIC, "client login is missing")
        else:
            check("authorization" not in call.headers, "client login belongs in the body")
            check(fields.pop("client_id", "") == CLIENT_ID, "client_id is wrong")
            check(fields.pop("client_secret", "") == CLIENT_SECRET, "client_secret is wrong")
        grant = fields.pop("grant_type", "")
        if grant == "authorization_code":
            return self._exchange(fields)
        check(grant == "refresh_token", f"grant_type {grant!r} is not documented")
        check(self.spec.refresh_extra is not None, "this provider has no refresh")
        return self._refresh(fields)

    def _check_headers(self, call: Call) -> None:
        for name, value in self.spec.headers.items():
            check(call.headers.get(name) == value, f"the header {name} is missing")

    def _exchange(self, fields: dict[str, str]) -> Answer:
        code = fields.pop("code", "")
        check(fields.pop("redirect_uri", "") == REDIRECT_URI, "redirect_uri differs")
        if self.spec.pkce:
            verifier = fields.pop("code_verifier", "")
            digest = hashlib.sha256(verifier.encode()).digest()
            proof = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            check(43 <= len(verifier) <= 128, "code_verifier has a wrong length")
            check(proof == self.challenge, "code_verifier does not fit the challenge")
        self._check_extra(fields, self.spec.exchange_extra)
        if not self.code or code != self.code:
            return self._refused("invalid_grant")
        self.code = ""
        return self._issue("code")

    def _refresh(self, fields: dict[str, str]) -> Answer:
        token = fields.pop("refresh_token", "")
        self._check_extra(fields, self.spec.refresh_extra or ())
        check(token not in self.used_refresh, "a refresh token was used twice")
        if self.refuse_refresh or token != self.refresh:
            return self._refused("invalid_grant")
        self.refreshes += 1
        if self.spec.rotates:
            self.used_refresh.append(token)
        return self._issue("refresh")

    def _check_extra(self, fields: dict[str, str], names: tuple[str, ...]) -> None:
        values = {
            "scope": self.spec.scope_separator.join(self.spec.scopes),
            "state": self.state,
        }
        expected = {name: values[name] for name in names}
        if "scope" in names:
            # RFC 6749, section 6: the scopes of the sign-in or fewer, in any order.
            asked = set(fields.get("scope", "").split(self.spec.scope_separator))
            check(asked <= set(self.spec.scopes), f"scopes never approved: {sorted(asked)}")
            fields = {**fields, "scope": expected["scope"]} if "scope" in fields else fields
        check(fields == expected, f"extra sign-in fields {fields}, not {expected}")

    def _refused(self, error: str) -> Answer:
        body = {"error": error, "error_description": "simulated"}
        return Answer(200 if self.spec.errors_with_200 else 400, json=body)

    def _issue(self, grant: str) -> Answer:
        self.generation += 1
        self.access = f"access-{self.tag}-{self.generation}-end"
        body: dict[str, Any] = {"access_token": self.access, "token_type": "bearer"}
        if self.spec.refresh_extra is not None:
            if self.spec.rotates or not self.refresh:
                self.refresh = f"refresh-{self.tag}-{self.generation}-end"
            if grant == "code" or not self.spec.omits_refresh:
                body["refresh_token"] = self.refresh
        if self.lifetime is not None:
            body["expires_in"] = self.lifetime
        return Answer(200, json={**body, **self.spec.answer()})

    # -- events ----------------------------------------------------------------------

    def expire(self) -> None:
        """The access token stops working; a refresh gives a new one."""
        self.access = "expired"

    def end_access(self) -> None:
        """The person removed the app: neither token works any more."""
        self.access = "revoked"
        self.refuse_refresh = True

    def renew(self) -> None:
        """Before signing in again: another key; the browser needs nothing."""

    def revoke(self, call: Call) -> Answer:
        spec = self.spec.revoke
        assert spec is not None
        check(call.method == spec.method, f"giving a token back takes {spec.method}")
        self._check_headers(call)
        bearer = call.headers.get("authorization", "")
        if spec.style == "bearer":
            token = bearer.removeprefix("Bearer ")
        elif spec.style == "basic_json":
            check(bearer == _BASIC, "client login is missing")
            token = (call.json or {}).get(spec.json_field, "")
        elif spec.style == "basic_form":
            check(bearer == _BASIC, "client login is missing")
            check(set(call.form) == {"token"}, "only the token belongs in the form")
            token = call.form["token"]
        elif spec.style == "json":
            fields = dict(call.json or {})
            token = fields.pop("token", "")
            hint = fields.pop("token_type_hint", "access_token")
            check(hint in ("access_token", "refresh_token"), "an unknown token type")
            client = {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}
            check(fields == client, "client login is missing")
        elif spec.style == "access_json":
            fields = dict(call.json or {})
            token = fields.pop("accessToken", "")
            client = {"clientId": CLIENT_ID, "clientSecret": CLIENT_SECRET}
            check(fields == client, "client login is missing")
        else:
            token = call.form.get("token", "")
        known = {self.access: "access", self.refresh: "refresh"}
        check(token in known, "an unknown token is given back")
        if spec.style not in ("form", "json") and known[token] == "refresh":
            return Answer(401)  # these take access tokens only
        self.revoked.append(known[token])
        if spec.answer is not None:
            return Answer(200, json=spec.answer)
        return Answer(204 if spec.style != "form" else 200)
