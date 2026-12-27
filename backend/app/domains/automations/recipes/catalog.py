"""The recipes of this release, in the order of the gallery."""

from __future__ import annotations

from app.domains.automations.recipes.base import Recipe
from app.domains.automations.recipes.dates_ahead import DATES_AHEAD
from app.domains.automations.recipes.repeat_question import REPEAT_QUESTION
from app.domains.automations.recipes.source_problems import SOURCE_PROBLEMS
from app.domains.automations.recipes.topic_watch import TOPIC_WATCH
from app.domains.automations.recipes.weekly_changes import WEEKLY_CHANGES

RECIPES: tuple[Recipe, ...] = (
    WEEKLY_CHANGES,
    TOPIC_WATCH,
    DATES_AHEAD,
    REPEAT_QUESTION,
    SOURCE_PROBLEMS,
)
