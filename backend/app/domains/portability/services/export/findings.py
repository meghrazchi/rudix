"""Warnings of one export run: ``problems`` fail a strict export, ``notes`` never do."""

from __future__ import annotations

from dataclasses import dataclass, field


class StrictExportError(Exception):
    """``strict`` was requested and a file, vector or graph problem was found."""


@dataclass(slots=True)
class Findings:
    warnings: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def problem(self, message: str) -> None:
        self.problems.append(message)
        self.warnings.append(message)

    def note(self, message: str) -> None:
        self.warnings.append(message)

    def enforce(self, strict: bool) -> None:
        if strict and self.problems:
            raise StrictExportError(f"export found {len(self.problems)} problem(s) in strict mode")
