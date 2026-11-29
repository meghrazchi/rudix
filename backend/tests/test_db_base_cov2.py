"""SQLite compatibility helpers installed by ``app.db.base`` for the test metadata."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from sqlalchemy import create_engine, inspect

from app.db import base


def _bind(dialect: str, connection: Any) -> Any:
    return SimpleNamespace(dialect=SimpleNamespace(name=dialect), connection=connection)


def test_compat_functions_are_only_installed_on_sqlite() -> None:
    created: list[Any] = []
    raw = SimpleNamespace(create_function=lambda *a, **k: created.append(a))

    base._register_sqlite_compat_functions(_bind("postgresql", raw))
    base._register_sqlite_compat_functions(SimpleNamespace())  # no dialect at all
    base._register_sqlite_compat_functions(_bind("sqlite", None))  # no raw connection
    base._register_sqlite_compat_functions(_bind("sqlite", SimpleNamespace()))  # no driver hook
    assert created == []


def test_compat_functions_use_the_driver_connection_when_needed() -> None:
    registered: dict[int, Any] = {}

    def create_function(name: str, arity: int, func: Any, deterministic: bool = False) -> None:
        assert name == "to_tsvector" and deterministic is True
        registered[arity] = func

    driver = SimpleNamespace(create_function=create_function)
    base._register_sqlite_compat_functions(
        _bind("sqlite", SimpleNamespace(driver_connection=driver))
    )

    assert sorted(registered) == [1, 2]
    to_tsvector = registered[2]
    assert to_tsvector("english", "Hello World") == "Hello World"
    assert to_tsvector("english", None) == ""
    assert to_tsvector() == ""
    assert registered[1](42) == "42"


def test_create_all_recreates_the_alias_table_after_use() -> None:
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            base._create_all_without_alias(conn)
            tables = inspect(conn).get_table_names()
        assert "authorization_decision_logs" in tables
        assert "authorization_decision_log" not in tables
        assert "authorization_decision_log" in base.Base.metadata.tables
    finally:
        engine.dispose()


def test_create_all_without_the_alias_still_creates_tables() -> None:
    alias = base.Base.metadata.tables["authorization_decision_log"]
    base.Base.metadata._remove_table("authorization_decision_log", None)  # type: ignore[attr-defined]
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            base._create_all_without_alias(conn)
            tables = inspect(conn).get_table_names()
        assert "authorization_decision_logs" in tables
        assert "authorization_decision_log" not in base.Base.metadata.tables
    finally:
        engine.dispose()
        base.Base.metadata._add_table("authorization_decision_log", None, alias)  # type: ignore[attr-defined]
