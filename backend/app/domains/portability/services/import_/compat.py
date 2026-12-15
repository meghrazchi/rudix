"""Format and schema compatibility of an archive with this build (R17-06, plan section 5).

The importer reads every 2.x format version, refuses another major version and an archive
written at an Alembic revision this build does not know (a newer release; import is forward
only, upgrade the target first), and upcasts rows from older revisions through
``domains/portability/upcasters.py``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from app.domains.portability.archive.manifest import FORMAT_VERSION, check_format_version
from app.domains.portability.services.import_.schemas import Issue
from app.domains.portability.upcasters import BASELINE_REVISION

_SAFE_TEXT = re.compile(r"[A-Za-z0-9_.+-]{1,64}")
BACKEND_DIR: Final[Path] = Path(__file__).resolve().parents[5]


@dataclass(frozen=True, slots=True)
class TargetSchema:
    """Alembic revisions of this build from the oldest to the head."""

    chain: tuple[str, ...]

    @property
    def head(self) -> str:
        return self.chain[-1]


def load_target_schema(backend_dir: Path = BACKEND_DIR) -> TargetSchema:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "alembic"))
    script = ScriptDirectory.from_config(config)
    chain = tuple(rev.revision for rev in reversed(list(script.walk_revisions())))
    return TargetSchema(chain=chain)


def _safe(value: str) -> str:
    return value if _SAFE_TEXT.fullmatch(value) else "unknown"


def check_head(manifest_head: str, source_version: str, target: TargetSchema) -> Issue | None:
    """An error when the archive was written at a revision newer than, older than the baseline
    of, or foreign to, the target.

    The chain is linear (``script.walk_revisions`` from the single head); a branched history
    would need a different position check. Archives older than ``BASELINE_REVISION`` predate
    the exported schema the upcasters start from and are refused.
    """
    if manifest_head in target.chain:
        baseline = BASELINE_REVISION
        if baseline in target.chain and target.chain.index(manifest_head) < target.chain.index(
            baseline
        ):
            return Issue(
                code="archive_older_than_supported",
                severity="error",
                message=(
                    "The archive was exported by a Rudix release that is too old to import "
                    f"(schema {_safe(manifest_head)}). Upgrade the source instance, export "
                    "again, and validate the new archive."
                ),
            )
        return None
    return Issue(
        code="archive_newer_than_target",
        severity="error",
        message=(
            "The archive was exported by a newer Rudix release. Upgrade this instance to "
            f"Rudix {_safe(source_version)} or later (schema {_safe(manifest_head)}), then "
            "validate again."
        ),
    )


def minor_is_newer(version: str) -> bool:
    """Whether ``version`` is a 2.x minor newer than this build writes."""
    _, minor = check_format_version(version)
    _, own_minor = check_format_version(FORMAT_VERSION)
    return minor > own_minor
