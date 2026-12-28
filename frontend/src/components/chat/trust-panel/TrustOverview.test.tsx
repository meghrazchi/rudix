import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { TrustOverview } from "@/components/chat/trust-panel/TrustOverview";

type Props = Parameters<typeof TrustOverview>[0];

const CITATIONS = [
  { document_id: "a", chunk_id: "1", filename: "a.pdf", page_number: 2 },
  { document_id: "b", chunk_id: "2", filename: null },
] as Props["citations"];

function claim(index: number, status: string, citations: number[] = []) {
  return {
    claim_index: index,
    claim_text: `Statement ${index}`,
    support_status: status,
    support_score: 0.123,
    citation_indices: citations,
  };
}

function show(over: Partial<Props> = {}) {
  const onOpenCitation = vi.fn();
  const { container } = render(
    <TrustOverview
      category="high"
      notices={[]}
      trustMetadata={null}
      citations={[]}
      onOpenCitation={onOpenCitation}
      {...over}
    />,
  );
  return { onOpenCitation, container };
}

describe("TrustOverview", () => {
  it("explains the support in sentences, without scores", () => {
    const { container } = show({
      category: "low",
      notices: ["Ask legal before you publish."],
      citations: CITATIONS,
      trustMetadata: {
        confidence: {
          reasons: [
            { code: "stale_sources", label: "x", impact: "negative" },
            { code: "not_a_known_code", label: "Raw", impact: "negative" },
          ],
        },
      } as never,
    });
    expect(screen.getByText(/only weakly/)).toBeInTheDocument();
    expect(screen.getByText("It rests on 2 files.")).toBeInTheDocument();
    expect(
      screen.getByText("Some files may be out of date."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Ask legal before you publish."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Raw")).toBeNull();
    expect(container.textContent).not.toMatch(/%|\d\.\d/);
  });

  it("says for each statement whether the files contain it, and where", async () => {
    const { onOpenCitation } = show({
      citations: CITATIONS,
      trustMetadata: {
        grounded_verification: {
          claims: [
            claim(1, "supported", [1, 1, 9]),
            claim(2, "partially_supported"),
            claim(3, "conflicting"),
            claim(4, "unsupported"),
          ],
        },
      } as never,
    });
    expect(screen.getByText("Found in your files")).toBeInTheDocument();
    expect(screen.getAllByText(/Only partly found/)).toHaveLength(2);
    expect(screen.getByText(/Not found in your files/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Source 1" }));
    expect(onOpenCitation).toHaveBeenCalledWith(CITATIONS[0]);
  });

  it("lists the files and opens them", async () => {
    const { onOpenCitation } = show({ citations: CITATIONS });
    expect(screen.getByText("Page 2")).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: /Unknown document/ }),
    );
    expect(onOpenCitation).toHaveBeenCalledWith(CITATIONS[1]);
  });

  it("says only how well the files support an answer without sources", () => {
    show({ category: "medium" });
    expect(screen.getByText(/in part/)).toBeInTheDocument();
    expect(screen.queryByRole("list")).toBeNull();
  });
});
