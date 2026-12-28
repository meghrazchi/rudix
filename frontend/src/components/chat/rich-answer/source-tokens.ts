// Puts the numbers of the sentence sources into the answer text, for the
// Markdown renderer only: the text that is stored, copied, or exported stays
// clean. A number travels as a token of two private-use characters that no
// reader can type and that are replaced when an answer contains them, so
// "[2]" in the text of an answer stays text.

import type { SentenceSourceResponse } from "@/lib/api/chat";

const OPEN = "\uE000";
const CLOSE = "\uE001";
const TOKEN_CHARS = /[\uE000\uE001]/g;
export const SOURCE_TOKEN_PATTERN = /\uE000(\d+(?:,\d+)*)\uE001/g;

const FENCED = /^\s*(?:`{3}|~{3})/;

/**
 * `text` with a token behind every sentence of `sources`. The positions count
 * UTF-16 units, like string indexes here. Numbers without a citation and
 * ranges outside the text are left out.
 */
export function withSourceTokens(
  text: string,
  sources: SentenceSourceResponse[],
  citationCount: number,
): string {
  const clean = text.replace(TOKEN_CHARS, "\uFFFD");
  let marked = "";
  let cursor = 0;
  for (const { start, end, citation_numbers: numbers } of [...sources].sort(
    (a, b) => a.end - b.end,
  )) {
    const shown = numbers.filter((n) => n >= 1 && n <= citationCount);
    if (shown.length === 0 || end < cursor || end > clean.length) continue;
    // A number on the line of a closing fence would keep the block open.
    const gap = FENCED.test(clean.slice(start, end)) ? "\n\n" : "\u00A0";
    marked += `${clean.slice(cursor, end)}${gap}${OPEN}${shown.join(",")}${CLOSE}`;
    cursor = end;
  }
  return marked + clean.slice(cursor);
}
