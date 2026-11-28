// Splits answer Markdown into blocks for incremental rendering (R05-12).
//
// A block ends at a blank line outside a code fence, and a fence always starts
// a new block (a fence may interrupt a paragraph, so this keeps its meaning).
// While an answer streams, every block but the last is closed: its source no
// longer changes, so its rendered DOM is reused as more text arrives.

export type MarkdownBlock = {
  source: string;
  /** The block starts a code fence that the text never closes. */
  openFence: boolean;
  /** Body of an open fence (the lines after the opening fence line). */
  fenceBody: string;
};

const FENCE_OPEN = /^ {0,3}(`{3,}|~{3,})/;
const BLANK = /^\s*$/;

function closesFence(line: string, fence: string): boolean {
  const match = /^ {0,3}(`{3,}|~{3,})\s*$/.exec(line);
  return (
    match !== null &&
    match[1][0] === fence[0] &&
    match[1].length >= fence.length
  );
}

export function splitMarkdownBlocks(text: string): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = [];
  let lines: string[] = [];
  let fence: string | null = null;

  const flush = (openFence: boolean) => {
    if (lines.length === 0) return;
    blocks.push({
      source: lines.join("\n"),
      openFence,
      fenceBody: openFence ? lines.slice(1).join("\n") : "",
    });
    lines = [];
  };

  for (const line of text.split("\n")) {
    if (fence !== null) {
      lines.push(line);
      if (closesFence(line, fence)) {
        fence = null;
        flush(false);
      }
      continue;
    }
    const opening = FENCE_OPEN.exec(line);
    if (opening) {
      flush(false);
      fence = opening[1];
      lines.push(line);
      continue;
    }
    if (BLANK.test(line)) {
      flush(false);
      continue;
    }
    lines.push(line);
  }
  flush(fence !== null);
  return blocks;
}
