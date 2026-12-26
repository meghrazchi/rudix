/**
 * Run history comes from the server. Earlier releases kept it in the browser, where it was
 * shared by every user and organization of that browser: that key is only removed.
 */

export const LEGACY_HISTORY_KEY = "rudix.evaluations.run-history.v1";

export function dropStoredRunHistory(): void {
  window.localStorage.removeItem(LEGACY_HISTORY_KEY);
}
