/** The ready-made automations these pages can explain, in the order shown. */
export const RECIPES = [
  "weekly_changes",
  "topic_watch",
  "dates_ahead",
  "repeat_question",
  "source_problems",
] as const;

export type RecipeKey = (typeof RECIPES)[number];

/** Null for one of a newer server: its card would have no words. */
export const recipeOf = (key: string): RecipeKey | null =>
  RECIPES.find((known) => known === key) ?? null;

/** Time zone of this browser; new automations use it. */
export const browserZone = () =>
  Intl.DateTimeFormat().resolvedOptions().timeZone;
