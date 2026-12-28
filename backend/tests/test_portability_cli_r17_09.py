"""R17-09: operator CLI (passphrase input, org_export.py, org_import.py)."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import cli_ops
from app.application.portability.cli_support import CliError, PassphraseSource, read_passphrase
from app.core.config import settings
from app.domains.portability.services import org_lifecycle
from app.domains.portability.services.export.options import ExportOptions
from app.domains.portability.services.import_.schemas import (
    EmbeddingPlan,
    ImportPlan,
    ImportValidationReport,
)
from app.models.organization import Organization
from app.models.portability import WorkspacePortabilityJob
from app.models.usage import AuditLog
from tests.portability_import_support import FakeStore

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
PASS = "correct horse battery staple"


def load(name: str) -> ModuleType:
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(SCRIPTS))


# ---- passphrase input ---------------------------------------------------------------------


def test_passphrase_sources(tmp_path: Path) -> None:
    assert read_passphrase(PassphraseSource(env_name="P"), environ={"P": "abc\n"}) == "abc"
    with pytest.raises(CliError, match="not set"):
        read_passphrase(PassphraseSource(env_name="P"), environ={})
    file = tmp_path / "p"
    file.write_text("from-file\r\n")
    assert read_passphrase(PassphraseSource(file=file)) == "from-file"
    file.write_bytes(b"x" * 5000)
    with pytest.raises(CliError, match="too long"):
        read_passphrase(PassphraseSource(file=file))
    with pytest.raises(CliError, match="could not be read"):
        read_passphrase(PassphraseSource(file=tmp_path / "missing"))
    file.write_bytes(b"\xff\xfe")
    with pytest.raises(CliError, match="could not be read"):
        read_passphrase(PassphraseSource(file=file))
    read_end, write_end = os.pipe()
    os.write(write_end, b"from-fd\n")
    os.close(write_end)
    assert read_passphrase(PassphraseSource(fd=read_end)) == "from-fd"
    os.close(read_end)
    read_end, write_end = os.pipe()
    os.write(write_end, b"y" * 3000)
    os.write(write_end, b"y" * 3000)
    os.close(write_end)
    with pytest.raises(CliError, match="too long"):
        read_passphrase(PassphraseSource(fd=read_end))
    os.close(read_end)


def test_prompt_confirms_and_rejects_empty() -> None:
    answers = iter(["secret-1", "secret-1"])
    assert read_passphrase(PassphraseSource(), confirm=True, prompt=lambda _: next(answers)) == (
        "secret-1"
    )
    answers = iter(["a", "b"])
    with pytest.raises(CliError, match="differ"):
        read_passphrase(PassphraseSource(), confirm=True, prompt=lambda _: next(answers))
    with pytest.raises(CliError, match="empty"):
        read_passphrase(PassphraseSource(), prompt=lambda _: "")
    assert read_passphrase(PassphraseSource(), prompt=lambda _: "single") == "single"


# ---- operations ---------------------------------------------------------------------------


class Fakes:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.store = FakeStore()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.outcome = "completed"
        self.key: str | None = None
        self.sha: str | None = None
        self.rollback_error: Exception | None = None

    def env(self) -> cli_ops.CliEnv:
        async def run_export(**kw: Any) -> str:
            self.calls.append(("export", kw))
            job = await self.db.get(WorkspacePortabilityJob, kw["job_id"])
            assert job is not None
            job.archive_object_key = self.key
            job.archive_sha256 = self.sha
            await self.db.commit()
            return self.outcome

        async def run_validation(**kw: Any) -> str:
            self.calls.append(("validate", kw))
            job = await self.db.get(WorkspacePortabilityJob, kw["job_id"])
            assert job is not None
            job.status = "validated"
            job.plan_json = report().model_dump(mode="json")
            await self.db.commit()
            return "validated"

        async def run_apply(**kw: Any) -> str:
            self.calls.append(("apply", kw))
            return self.outcome

        async def rollback(job: WorkspacePortabilityJob) -> dict[str, int]:
            if self.rollback_error:
                raise self.rollback_error
            return {"rows": 3}

        return cli_ops.CliEnv(
            session_factory=lambda: self.db,
            storage=self.store,
            run_export=run_export,
            run_validation=run_validation,
            run_apply=run_apply,
            rollback=rollback,
        )


def report() -> ImportValidationReport:
    plan = ImportPlan(
        format_version="2.0",
        source_alembic_head="a",
        target_alembic_head="b",
        id_mode="remap",
        embedding=EmbeddingPlan(decision="none", reason="r"),
    )
    return ImportValidationReport(ok=True, plan=plan)


@pytest.fixture(autouse=True)
def small(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "portability_upload_min_part_bytes", 4)
    monkeypatch.setattr(settings, "portability_upload_max_chunk_bytes", 8)


@pytest.fixture
async def org(db_session: AsyncSession) -> UUID:
    organization = Organization(name="O", slug=f"o-{uuid4().hex[:6]}")
    db_session.add(organization)
    await db_session.commit()
    return organization.id


async def actions(db: AsyncSession) -> list[str]:
    return list((await db.execute(select(AuditLog.action))).scalars())


def test_part_size_respects_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli_ops.part_size() == 8
    monkeypatch.setattr(settings, "portability_upload_min_part_bytes", 6)
    monkeypatch.setattr(settings, "portability_upload_max_chunk_bytes", 4096)
    assert cli_ops.part_size() == 4096


async def test_export_writes_a_private_file_and_audits(
    db_session: AsyncSession, org: UUID, tmp_path: Path
) -> None:
    import hashlib

    fakes = Fakes(db_session)
    data = b"archive-bytes"
    fakes.store.objects["k"] = data
    fakes.key, fakes.sha = "k", hashlib.sha256(data).hexdigest()

    async def fake_open(client: Any, key: str, range_header: Any) -> Any:
        async def chunks() -> Any:
            yield data

        from app.domains.portability.services import archive_storage

        return archive_storage.ArchiveDownload(200, {}, chunks())

    from app.domains.portability.services import archive_storage

    original = archive_storage.open_download
    archive_storage.open_download = fake_open  # type: ignore[assignment]
    try:
        out = tmp_path / "o.rxa"
        result = await cli_ops.export_organization(
            fakes.env(), organization_id=org, output=out, options=ExportOptions(), passphrase=PASS
        )
        assert out.read_bytes() == data and (out.stat().st_mode & 0o777) == 0o600
        assert result["sha256"] == fakes.sha and result["size_bytes"] == len(data)
        with pytest.raises(CliError, match="already exists"):
            await cli_ops.export_organization(
                fakes.env(),
                organization_id=org,
                output=out,
                options=ExportOptions(),
                passphrase=PASS,
            )
        fakes.sha = "0" * 64
        await db_session.execute(
            WorkspacePortabilityJob.__table__.update().values(status="completed")
        )
        await db_session.commit()
        bad = tmp_path / "bad.rxa"
        with pytest.raises(CliError, match="checksum"):
            await cli_ops.export_organization(
                fakes.env(),
                organization_id=org,
                output=bad,
                options=ExportOptions(),
                passphrase=PASS,
            )
        assert not bad.exists()
    finally:
        archive_storage.open_download = original  # type: ignore[assignment]
    names = await actions(db_session)
    assert "organization_data.export.requested" in names
    assert "organization_data.export.downloaded" in names
    rows = (await db_session.execute(select(AuditLog))).scalars().all()
    assert all(PASS not in str(r.metadata_json) for r in rows)
    assert all(r.metadata_json["surface"] == "cli" for r in rows)


async def test_export_failures(db_session: AsyncSession, org: UUID, tmp_path: Path) -> None:
    fakes = Fakes(db_session)
    with pytest.raises(CliError, match="not found"):
        await cli_ops.export_organization(
            fakes.env(),
            organization_id=uuid4(),
            output=tmp_path / "a",
            options=ExportOptions(),
            passphrase=PASS,
        )
    fakes.outcome = "failed"
    with pytest.raises(CliError, match="did not complete"):
        await cli_ops.export_organization(
            fakes.env(),
            organization_id=org,
            output=tmp_path / "b",
            options=ExportOptions(),
            passphrase=PASS,
        )
    assert "organization_data.job.failed" in await actions(db_session)
    job = (await db_session.execute(select(WorkspacePortabilityJob))).scalar_one()
    job.status = "running"
    await db_session.commit()
    with pytest.raises(CliError, match="already running"):
        await cli_ops.export_organization(
            fakes.env(),
            organization_id=org,
            output=tmp_path / "c",
            options=ExportOptions(),
            passphrase=PASS,
        )


async def test_validate_apply_resume_rollback_status(
    db_session: AsyncSession, org: UUID, tmp_path: Path
) -> None:
    fakes = Fakes(db_session)
    env = fakes.env()
    archive = tmp_path / "a.rxa"
    archive.write_bytes(b"0123456789abcdefXYZ")
    with pytest.raises(CliError, match="could not be read"):
        await cli_ops.validate_archive(
            env, organization_id=org, archive=tmp_path / "none", passphrase=PASS
        )
    result = await cli_ops.validate_archive(
        env, organization_id=org, archive=archive, passphrase=PASS
    )
    assert result["outcome"] == "validated" and result["report"]["ok"] is True
    job_id = UUID(result["job_id"])
    assert len(fakes.store.objects) == 3  # 8 + 8 + 3 bytes
    with pytest.raises(CliError, match="Only a failed"):
        await cli_ops.apply_import(
            env, organization_id=org, job_id=job_id, passphrase=PASS, resume=True
        )
    mapping = tmp_path / "m.json"
    mapping.write_text("[1]")
    with pytest.raises(CliError, match="mapping file"):
        await cli_ops.apply_import(
            env, organization_id=org, job_id=job_id, passphrase=PASS, mapping_file=mapping
        )
    mapping.write_text(json.dumps({"members": {"A@x.io": None}}))
    done = await cli_ops.apply_import(
        env,
        organization_id=org,
        job_id=job_id,
        passphrase=PASS,
        mapping_file=mapping,
        send_set_password_emails=True,
        owner_email="Boss@X.io",
    )
    assert done["outcome"] == "completed"
    job = await db_session.get(WorkspacePortabilityJob, job_id)
    assert job is not None
    assert job.parameters_json["apply"]["mapping"]["members"] == {"a@x.io": None}
    assert job.parameters_json["apply"]["audience"] == "operator"
    assert job.parameters_json["apply"]["owner_email"] == "boss@x.io"
    with pytest.raises(CliError, match="owner address"):
        await cli_ops.apply_import(
            env, organization_id=org, job_id=job_id, passphrase=PASS, owner_email="nope"
        )

    again = await cli_ops.apply_import(
        env, organization_id=org, job_id=job_id, passphrase=PASS, mapping_file=None
    )
    assert again["outcome"] == "completed"
    job = await db_session.get(WorkspacePortabilityJob, job_id)
    assert job is not None
    job.status = "failed"
    await db_session.commit()
    with pytest.raises(CliError, match="validated before"):
        await cli_ops.apply_import(env, organization_id=org, job_id=job_id, passphrase=PASS)
    fakes.outcome = "failed"
    resumed = await cli_ops.apply_import(
        env, organization_id=org, job_id=job_id, passphrase=PASS, resume=True
    )
    assert resumed["outcome"] == "failed"
    assert "organization_data.job.failed" in await actions(db_session)

    job = await db_session.get(WorkspacePortabilityJob, job_id)
    assert job is not None
    job.plan_json = None
    await db_session.commit()
    with pytest.raises(CliError, match="no valid validation report"):
        await cli_ops.apply_import(env, organization_id=org, job_id=job_id, passphrase=PASS)

    assert (await cli_ops.rollback_import(env, organization_id=org, job_id=job_id))["removed"] == {
        "rows": 3
    }
    fakes.rollback_error = org_lifecycle.OrganizationLifecycleError("only a failed import")
    with pytest.raises(CliError, match="only a failed"):
        await cli_ops.rollback_import(env, organization_id=org, job_id=job_id)
    with pytest.raises(CliError, match="job was not found"):
        await cli_ops.import_status(env, org, uuid4())
    status = await cli_ops.import_status(env, org, job_id)
    assert status["report"] is None and status["target_organization_id"] is None
    job = await db_session.get(WorkspacePortabilityJob, job_id)
    assert job is not None
    job.target_organization_id = org
    await db_session.commit()
    assert (await cli_ops.import_status(env, org, job_id))["target_organization_id"] == str(org)


async def test_upload_errors_become_cli_errors(
    db_session: AsyncSession, org: UUID, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "portability_max_upload_bytes", 2048)
    monkeypatch.setattr(settings, "portability_upload_max_chunk_bytes", 4096)
    big = tmp_path / "big"
    big.write_bytes(b"x" * 4000)
    with pytest.raises(CliError, match="larger than this instance"):
        await cli_ops.validate_archive(
            Fakes(db_session).env(), organization_id=org, archive=big, passphrase=PASS
        )
    with pytest.raises(CliError, match="not found"):
        await cli_ops.validate_archive(
            Fakes(db_session).env(), organization_id=uuid4(), archive=big, passphrase=PASS
        )
    db_session.add(
        WorkspacePortabilityJob(
            organization_id=org, job_type="import", kind="full", status="running"
        )
    )
    await db_session.commit()
    tiny = tmp_path / "tiny"
    tiny.write_bytes(b"x" * 10)
    with pytest.raises(CliError, match="already running"):
        await cli_ops.validate_archive(
            Fakes(db_session).env(), organization_id=org, archive=tiny, passphrase=PASS
        )


def test_default_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.clients.object_storage_client as storage_client

    monkeypatch.setattr(storage_client, "get_object_storage_client", lambda **_: None)
    with pytest.raises(CliError, match="not configured"):
        cli_ops.default_env()
    monkeypatch.setattr(storage_client, "get_object_storage_client", lambda **_: object())
    assert cli_ops.default_env().storage is not None


# ---- scripts -----------------------------------------------------------------------------


def test_org_export_script(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load("org_export")
    org_id = uuid4()
    argv = [
        "--organization-id", str(org_id), "--output", str(tmp_path / "o"),
        "--passphrase-env", "ARCHIVE_PASSPHRASE", "--strict", "--freeze", "--no-objects",
        "--no-vectors", "--no-graph", "--exclude-evaluation-results",
        "--date-from", "2026-01-01T00:00:00", "--date-scope", "chat",
    ]  # fmt: skip
    args = module.parse_args(argv)
    options = module.options_from_args(args)
    assert options.strict and options.freeze and not options.include_objects
    assert options.date_scopes == frozenset({"chat"}) and options.date_from is not None
    assert module.options_from_args(module.parse_args(argv[:4])).date_scopes == frozenset(
        {"chat", "usage", "audit"}
    )
    seen: dict[str, Any] = {}

    async def fake_export(env: Any, **kw: Any) -> dict[str, Any]:
        seen.update(kw)
        return {"job_id": "j", "sha256": "s"}

    monkeypatch.setattr(cli_ops, "export_organization", fake_export)
    monkeypatch.setattr(cli_ops, "default_env", lambda: object())
    monkeypatch.setenv("ARCHIVE_PASSPHRASE", PASS)
    assert module.main(argv) == 0
    assert seen["passphrase"] == PASS and seen["organization_id"] == org_id
    assert json.loads(capsys.readouterr().out)["job_id"] == "j"
    monkeypatch.delenv("ARCHIVE_PASSPHRASE")
    assert module.main(argv) == 1
    assert "error:" in capsys.readouterr().err
    assert PASS not in capsys.readouterr().out


def test_org_import_script(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = load("org_import")
    org_id, job_id = str(uuid4()), str(uuid4())
    calls: list[tuple[str, dict[str, Any]]] = []

    def recorder(name: str) -> Callable[..., Any]:
        async def call(*args: Any, **kw: Any) -> dict[str, Any]:
            calls.append((name, {"args": args, **kw}))
            return {"ok": name}

        return call

    for name in ("validate_archive", "apply_import", "rollback_import", "import_status"):
        monkeypatch.setattr(cli_ops, name, recorder(name))
    monkeypatch.setattr(cli_ops, "default_env", lambda: object())
    monkeypatch.setenv("P", PASS)
    common = ["--organization-id", org_id]
    assert module.main(["validate", *common, "--archive", "a.rxa", "--passphrase-env", "P"]) == 0
    assert module.main(
        ["apply", *common, "--job-id", job_id, "--passphrase-env", "P", "--mapping", "m.json",
         "--send-set-password-emails", "--owner", "o@x.io"]
    ) == 0  # fmt: skip
    assert module.main(["resume", *common, "--job-id", job_id, "--passphrase-env", "P"]) == 0
    assert module.main(["rollback", *common, "--job-id", job_id]) == 0
    assert module.main(["status", *common, "--job-id", job_id]) == 0
    assert [name for name, _ in calls] == [
        "validate_archive", "apply_import", "apply_import", "rollback_import", "import_status",
    ]  # fmt: skip
    assert calls[1][1]["send_set_password_emails"] is True and calls[1][1]["resume"] is False
    assert calls[1][1]["owner_email"] == "o@x.io"
    assert calls[2][1]["resume"] is True and calls[2][1]["mapping_file"] is None
    assert calls[0][1]["passphrase"] == PASS
    monkeypatch.delenv("P")
    assert module.main(["validate", *common, "--archive", "a", "--passphrase-env", "P"]) == 1
    capsys.readouterr()
