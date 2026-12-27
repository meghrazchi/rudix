"""All recipes, by key. Adding one needs a review, tests, and texts in six languages."""

from __future__ import annotations

from importlib import import_module

from app.core.config import settings
from app.domains.automations.recipes.base import Recipe

_RECIPES: dict[str, Recipe] = {}


def register(recipe: Recipe) -> Recipe:
    if recipe.key in _RECIPES:
        raise ValueError(f"duplicate recipe {recipe.key!r}")
    _RECIPES[recipe.key] = recipe
    return recipe


def _load() -> None:
    """Import the recipe modules on first use; they import services that import this one."""
    if not _RECIPES:
        for recipe in import_module("app.domains.automations.recipes.catalog").RECIPES:
            register(recipe)


def get_recipe(key: str) -> Recipe | None:
    _load()
    return _RECIPES.get(key)


def all_recipes() -> list[Recipe]:
    _load()
    return list(_RECIPES.values())


def is_disabled(key: str) -> bool:
    """Turned off by the operator (``AUTOMATIONS_DISABLED_RECIPES``)."""
    listed = {item.strip() for item in settings.automations_disabled_recipes.split(",")}
    return key in listed
