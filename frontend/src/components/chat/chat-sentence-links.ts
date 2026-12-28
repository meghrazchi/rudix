// Ties the sentences of an answer to their sources when the answer text has no
// markers of its own. Only links the server checked are used: the claims of
// the answer verification, each with the citations that support it. A claim
// that is not found word for word in the answer adds nothing, so a number
// never stands behind a sentence nobody checked.

import { findCitationMarkers } from "@/components/chat/chat-citations";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { ClaimSupportRecord } from "@/lib/api/trust_metadata";

type Response = Pick<
  ChatTurn["response"],
  "answer" | "citations" | "trust_metadata"
>;

const LINKED_STATUSES: ReadonlySet<ClaimSupportRecord["support_status"]> =
  new Set(["supported", "partially_supported", "conflicting"]);
/** Shorter texts ("Yes.") would match in the wrong place. */
const MIN_CLAIM_CHARS = 12;
const MARKUP = /[*_`#>~]/;
const SENTENCE_END = /[.!?؟。۔]/;

/** `text` without markup, line breaks and case, and where each character was. */
function comparable(text: string): { text: string; positions: number[] } {
  let out = "";
  const positions: number[] = [];
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (MARKUP.test(char)) continue;
    const isSpace = /\s/.test(char);
    if (isSpace && (out === "" || out.endsWith(" "))) continue;
    const lower = char.toLowerCase();
    out += isSpace ? " " : lower.length === 1 ? lower : char;
    positions.push(index);
  }
  return { text: out, positions };
}

/** Where the sentence that contains `from` ends, before its full stop. */
function sentenceEnd(text: string, from: number): number {
  for (let index = from; index < text.length; index += 1) {
    if (text[index] === "\n") return index;
    const next = text[index + 1] ?? " ";
    if (SENTENCE_END.test(text[index]) && /[\s*_)"»”]/.test(next)) return index;
  }
  return text.length;
}

function insideCodeOrTable(text: string, position: number): boolean {
  const before = text.slice(0, position);
  const line = before.slice(before.lastIndexOf("\n") + 1);
  return before.split("```").length % 2 === 0 || line.startsWith("|");
}

/** Positions in the citation list for the citations a claim names. */
function claimSources(claim: ClaimSupportRecord, response: Response): number[] {
  // The numbers count the citations as they were checked; the ids make sure
  // that the list shown under the answer has the same source at that number.
  const checked = response.trust_metadata!.citations;
  return claim.citation_indices.flatMap((number) => {
    const source = checked[number - 1];
    const index = response.citations.findIndex(
      (citation) =>
        citation.document_id === source?.document_id &&
        citation.chunk_id === source.chunk_id,
    );
    return index >= 0 ? [index] : [];
  });
}

/** The answer with a `[n]` marker at the end of every sentence with a checked source. */
export function answerWithSourceMarkers(response: Response): string {
  const { answer, citations, trust_metadata: trust } = response;
  const claims = trust?.grounded_verification?.claims ?? [];
  if (
    citations.length === 0 ||
    claims.length === 0 ||
    findCitationMarkers(answer, citations.length).length > 0
  ) {
    return answer;
  }

  const haystack = comparable(answer);
  const sourcesAt = new Map<number, Set<number>>();
  for (const claim of claims) {
    if (!LINKED_STATUSES.has(claim.support_status)) continue;
    const needle = comparable(claim.claim_text).text.replace(
      /[\s.!?؟。۔]+$/,
      "",
    );
    if (needle.length < MIN_CLAIM_CHARS) continue;
    const found = haystack.text.indexOf(needle);
    if (found < 0) continue;
    const last = haystack.positions[found + needle.length - 1];
    const end = sentenceEnd(answer, last + 1);
    if (insideCodeOrTable(answer, end)) continue;
    const sources = claimSources(claim, response);
    if (sources.length === 0) continue;
    const known = sourcesAt.get(end) ?? new Set<number>();
    for (const source of sources) known.add(source);
    sourcesAt.set(end, known);
  }

  let marked = answer;
  for (const [end, sources] of [...sourcesAt].sort((a, b) => b[0] - a[0])) {
    const numbers = [...sources].sort((a, b) => a - b).map((n) => n + 1);
    marked = `${marked.slice(0, end).trimEnd()} [${numbers.join(", ")}]${marked.slice(end)}`;
  }
  return marked;
}
