import { describe, expect, it } from "vitest";

import { answerWithSourceMarkers } from "@/components/chat/chat-sentence-links";

type Response = Parameters<typeof answerWithSourceMarkers>[0];

const A = { document_id: "a", chunk_id: "1" };
const B = { document_id: "b", chunk_id: "2" };

function mark(
  answer: string,
  claims: [text: string, sources: number[], status?: string][],
  over: { citations?: unknown[]; checked?: unknown[] } = {},
): string {
  return answerWithSourceMarkers({
    answer,
    citations: over.citations ?? [A, B],
    trust_metadata: {
      citations: over.checked ?? [A, B],
      grounded_verification: {
        claims: claims.map(([claim_text, citation_indices, status]) => ({
          claim_text,
          citation_indices,
          support_status: status ?? "supported",
        })),
      },
    },
  } as unknown as Response);
}

describe("answerWithSourceMarkers", () => {
  it("puts the number at the end of the checked sentence", () => {
    expect(
      mark("Staff get **30 days**\nof leave. It ends in March.", [
        ["Staff get 30 days of leave.", [1]],
        ["it ends in march", [2, 1]],
      ]),
    ).toBe("Staff get **30 days**\nof leave [1]. It ends in March [1, 2].");
  });

  it("collects the sources of two claims in one sentence", () => {
    expect(
      mark("Staff get 30 days and may carry over 5", [
        ["Staff get 30 days", [2]],
        ["may carry over 5", [1]],
      ]),
    ).toBe("Staff get 30 days and may carry over 5 [1, 2]");
  });

  it("stops at the line end of a list item", () => {
    expect(
      mark("- Hotels cost 120 euros\n- Trains", [
        ["Hotels cost 120 euros", [1]],
      ]),
    ).toBe("- Hotels cost 120 euros [1]\n- Trains");
  });

  it("maps to the list shown, by file and passage", () => {
    expect(
      mark("Hotels cost 120 euros.", [["Hotels cost 120 euros", [1]]], {
        checked: [B],
      }),
    ).toBe("Hotels cost 120 euros [2].");
  });

  it("adds nothing that was not checked or not found", () => {
    const answer = "Hotels cost 120 euros. Yes.";
    for (const claims of [
      [],
      [["Hotels cost 120 euros", [1], "unsupported"]],
      [["Hotels cost 130 euros", [1]]],
      [["Hotels cost 120 euros", [7]]],
      [["Hotels cost 120 euros", []]],
      [["Yes.", [1]]],
    ] as Parameters<typeof mark>[1][]) {
      expect(mark(answer, claims)).toBe(answer);
    }
    expect(
      mark(answer, [["Hotels cost 120 euros", [1]]], { citations: [] }),
    ).toBe(answer);
    expect(
      answerWithSourceMarkers({
        answer,
        citations: [A] as never,
        trust_metadata: null,
      }),
    ).toBe(answer);
  });

  it("leaves markers of the answer, tables and code alone", () => {
    const claims: Parameters<typeof mark>[1] = [["Hotels cost 120 euros", [1]]];
    for (const answer of [
      "Hotels cost 120 euros [2].",
      "| Hotels cost 120 euros |",
      "```\nHotels cost 120 euros\n```",
    ]) {
      expect(mark(answer, claims)).toBe(answer);
    }
  });

  it("keeps positions when lower case has another length", () => {
    expect(
      mark("\u0130 Hotels cost 120 euros.", [["Hotels cost 120 euros", [1]]]),
    ).toBe("\u0130 Hotels cost 120 euros [1].");
  });
});
