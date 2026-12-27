/** What the AI judge rates; the names are part of the server's contract. */
export const JUDGE_METRICS = [
  "faithfulness",
  "correctness",
  "relevance",
] as const;

/** A score typed as a percentage: empty, or from 0 to 100. */
export function isPercentText(value: string): boolean {
  const number = Number(value);
  return value === "" || (number >= 0 && number <= 100);
}
