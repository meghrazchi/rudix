/**
 * A state from the server in words. A value the page does not know yet stays
 * readable instead of breaking the page.
 */
export function wordFor(
  known: readonly string[],
  value: string,
  translate: (value: string) => string,
): string {
  return known.includes(value) ? translate(value) : value.replaceAll("_", " ");
}
