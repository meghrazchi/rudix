"""A Canva person with folders, designs, a sheet, and export jobs."""
# ruff: noqa: RUF012

from __future__ import annotations

from datetime import datetime
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Service
from tests.connector_simulation.wire import Answer, Call, check, route

_PRODUCT, _RESEARCH, _OTHER = "FAFproduct", "FAFresearch", "FAFother"
_HOST = "api.canva.com"
_FILES = "export-download.canva.com"


class Canva(Service):
    key = "canva"
    docs = (
        "https://www.canva.dev/sources/connect/api/latest/api.yml",
        "https://www.canva.dev/docs/connect/api-reference/folders/list-folder-items/",
        "https://www.canva.dev/docs/apps/rest-apis/reference/exports/create-design-export-job/",
        "https://www.canva.dev/docs/connect/api-reference/exports/get-design-export-job/",
        "https://www.canva.dev/docs/apps/rest-apis/requests-responses/",
    )
    sign_in = SignIn(
        docs=("https://www.canva.dev/docs/connect/authentication/",),
        authorize_url="https://www.canva.com/api/oauth/authorize",
        token_url="https://api.canva.com/rest/v1/oauth/token",
        scopes=("design:content:read", "folder:read"),
        pkce=True,
        client_auth="basic",
        rotates=True,
        expires_in=14_400,
        revoke=Revoke("POST", "https://api.canva.com/rest/v1/oauth/revoke", "form"),
    )
    api_hosts = frozenset({_HOST})
    file_hosts = frozenset({_FILES})
    settings = {"folder_ids": [_PRODUCT], "max_file_size_mb": 1}
    pages = 4
    main_route = "folder_items"
    # Canva's error for an exhausted quota; it names no wait time.
    long_wait = 3600
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {
        "short_limit": "Canva's documentation names no wait time for a short limit",
    }

    def seed(self) -> None:
        self.folders: dict[str, dict[str, Any]] = {}
        self.designs: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, str] = {}
        self.hidden: set[str] = set()
        self.next_id = 0
        self._folder(_PRODUCT, "root", self.own("Product"))
        self._folder(_RESEARCH, _PRODUCT, self.own("Research"))
        self._folder(_OTHER, "root", self.own("Marketing"))
        self.first = self._design(_PRODUCT, self.own("Checkout"), self.own("Pay now"))
        self.second = self._design(_PRODUCT, self.own("Login"), self.own("Forgot it"))
        self.third = self._design(_PRODUCT, self.own("Search"), self.own("No results"))
        self.fourth = self._design(_RESEARCH, self.own("Interviews"), self.own("Wants less"))

    # -- data ------------------------------------------------------------------------

    def _folder(self, folder_id: str, parent: str, name: str) -> None:
        made = int(self.early().timestamp())
        self.folders[folder_id] = {
            "id": folder_id,
            "name": name,
            "parent": parent,
            "created_at": made,
            "updated_at": made,
        }

    def _design(
        self,
        folder: str,
        title: str,
        text: str,
        *,
        kind: str = "pdf",
        moment: datetime | None = None,
    ) -> str:
        self.next_id += 1
        design_id = f"DAF{self.next_id:04d}-{self.name}"
        made = int((moment or self.early()).timestamp())
        self.designs[design_id] = {
            "id": design_id,
            "title": title,
            "folder": folder,
            "created_at": made,
            "updated_at": made,
            "kind": kind,
            "content": self._content(kind, text),
            "refused": "",
        }
        self._expect(design_id)
        return design_id

    @staticmethod
    def _content(kind: str, text: str) -> bytes:
        if kind == "csv":
            return f"name,value\n{text},1\n".encode()
        return f"%PDF-1.7\n{text}\n%%EOF".encode()

    def _expect(self, design_id: str) -> None:
        design = self.designs[design_id]
        title = design.get("title") or "Untitled design"
        self.expected[design_id] = Expect(title, UNKNOWN, content=design["content"])

    def _touch(self, design_id: str) -> None:
        self.designs[design_id]["updated_at"] = int(self.tick().timestamp())

    def add_item(self, title: str, text: str) -> str:
        return self._design(_PRODUCT, title, text, moment=self.tick())

    def edit(self) -> None:
        self.designs[self.first]["content"] = self._content("pdf", self.own("Pay later"))
        self._touch(self.first)
        self._expect(self.first)

    def rename(self) -> None:
        self.designs[self.first]["title"] = self.own("Payment")
        self._touch(self.first)
        self._expect(self.first)

    def move(self) -> None:
        """Into a subfolder, and another one out of the chosen folder."""
        self.designs[self.first]["folder"] = _RESEARCH
        self.designs[self.second]["folder"] = _OTHER
        del self.expected[self.second]

    def delete(self) -> None:
        del self.designs[self.first]
        del self.expected[self.first]

    def access_lost(self) -> None:
        """A design and a subfolder are not shared with the person any more."""
        self.hidden |= {self.first, _RESEARCH}
        del self.expected[self.first]
        del self.expected[self.fourth]

    def add_sparse(self) -> None:
        design_id = self._design(_PRODUCT, "", "almost nothing known")
        del self.designs[design_id]["title"]
        self._expect(design_id)

    def add_odd(self) -> None:
        licensed = self._design(_PRODUCT, "Premium", "needs a licence")
        self.designs[licensed]["refused"] = "license_required"
        silent = self._design(_PRODUCT, "Video", "no text format")
        self.designs[silent]["kind"] = "mp4"
        huge = self._design(_PRODUCT, "Huge", "x" * 1_100_000)
        for design_id in (licensed, silent, huge):
            self.expected[design_id] = Expect(self.designs[design_id]["title"], UNKNOWN)
        self._design(_PRODUCT, "Sheet", self.own("Prices"), kind="csv")

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        code = "quota_exceeded" if seconds >= 60 else "too_many_requests"
        return self._error(429, code)

    def unauthorized(self) -> Answer:
        return self._error(401, "invalid_access_token")

    @staticmethod
    def _error(status: int, code: str) -> Answer:
        return Answer(status, json={"code": code, "message": "simulated"})

    @route("GET", "/rest/v1/users/me", host=_HOST)
    def _me(self, call: Call) -> Answer:
        user = {"user_id": f"user-{self.name}", "team_id": f"team-{self.name}"}
        return Answer(200, json={"team_user": user})

    def _visible(self, folder_id: str) -> bool:
        return folder_id == "root" or (folder_id in self.folders and folder_id not in self.hidden)

    @route("GET", "/rest/v1/folders/{folder}", host=_HOST)
    def _folder_one(self, call: Call, folder: str) -> Answer:
        if folder not in self.folders or folder in self.hidden:
            return self._error(404, "folder_not_found")
        return Answer(200, json={"folder": self._folder_json(folder)})

    def _folder_json(self, folder_id: str) -> dict[str, Any]:
        entry = self.folders[folder_id]
        return {key: entry[key] for key in ("id", "name", "created_at", "updated_at")}

    def _design_json(self, design: dict[str, Any]) -> dict[str, Any]:
        address = f"https://www.canva.com/api/design/{design['id']}.x"
        shown = {
            key: design[key] for key in ("id", "title", "created_at", "updated_at") if key in design
        }
        return {**shown, "urls": {"edit_url": address, "view_url": address}}

    @route(
        "GET",
        "/rest/v1/folders/{folder}/items",
        optional=("continuation", "limit", "item_types", "sort_by", "pin_status"),
        host=_HOST,
    )
    def _folder_items(self, call: Call, folder: str) -> Answer:
        if not self._visible(folder):
            return self._error(404, "folder_not_found")
        limit = int(call.query.get("limit", "50"))
        check(1 <= limit <= 100, "limit is from 1 to 100")
        kinds = call.query.get("item_types", "design,folder,image").split(",")
        check(set(kinds) <= {"design", "folder", "image", "brand_template"}, "an unknown type")
        rows: list[dict[str, Any]] = []
        if "folder" in kinds:
            rows += [
                {"type": "folder", "folder": self._folder_json(key)}
                for key, entry in self.folders.items()
                if entry["parent"] == folder and key not in self.hidden
            ]
        if "design" in kinds:
            rows += [
                {"type": "design", "design": self._design_json(design)}
                for key, design in self.designs.items()
                if design["folder"] == folder and key not in self.hidden
            ]
        token = call.query.get("continuation")
        shown, following = self.paging.cut(folder, rows, limit=limit, token=token, main=True)
        more = {"continuation": following} if following else {}
        return Answer(200, json={"items": shown, **more})

    def _open(self, design_id: str) -> dict[str, Any] | None:
        return None if design_id in self.hidden else self.designs.get(design_id)

    @route("GET", "/rest/v1/designs/{design}/export-formats", host=_HOST)
    def _export_formats(self, call: Call, design: str) -> Answer:
        found = self._open(design)
        if found is None:
            return self._error(404, "design_not_found")
        return Answer(200, json={"formats": {found["kind"]: {}, "png": {}}})

    @route("POST", "/rest/v1/exports", host=_HOST)
    def _create_export(self, call: Call) -> Answer:
        check(set(call.json) == {"design_id", "format"}, "design_id and format only")
        found = self._open(call.json["design_id"])
        if found is None:
            return self._error(404, "design_not_found")
        check(call.json["format"] == {"type": found["kind"]}, "a format the design has not")
        self.next_id += 1
        job = f"job-{self.next_id}"
        self.jobs[job] = found["id"]
        return Answer(200, json={"job": {"id": job, "status": "in_progress"}})

    @route("GET", "/rest/v1/exports/{job}", host=_HOST)
    def _export_job(self, call: Call, job: str) -> Answer:
        found = self._open(self.jobs.get(job, ""))
        if found is None:
            return self._error(404, "not_found")
        if found["refused"]:
            error = {"code": found["refused"], "message": "simulated"}
            return Answer(200, json={"job": {"id": job, "status": "failed", "error": error}})
        url = f"https://{_FILES}/files.{self.name}.x/{found['id']}?signature=simulated"
        return Answer(200, json={"job": {"id": job, "status": "success", "urls": [url]}})

    @route("GET", "/files.{rest:path}", optional=("signature",), host=_FILES)
    def _file(self, call: Call, rest: str) -> Answer:
        found = self._open(rest.rpartition("/")[2])
        if found is None:
            return Answer(403)
        return Answer(200, content=found["content"])


SIMULATION = Canva
