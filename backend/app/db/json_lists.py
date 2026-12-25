"""Reads JSON list columns in SQL on both dialects."""

from __future__ import annotations

from typing import Any

from sqlalchemy import ColumnElement, exists, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession


def json_elements(session: AsyncSession, column: Any) -> Any:
    """A table with one text ``value`` per element of the list in ``column``."""
    if session.get_bind().dialect.name == "postgresql":
        return func.json_array_elements_text(column).table_valued("value")
    return func.json_each(column).table_valued("value")


def json_list_contains(session: AsyncSession, column: Any, value: str) -> ColumnElement[bool]:
    if isinstance(column.type, JSONB) and session.get_bind().dialect.name == "postgresql":
        found: ColumnElement[bool] = column.contains([value])
        return found
    element = json_elements(session, column)
    return exists(select(1).select_from(element).where(element.c.value == value))
