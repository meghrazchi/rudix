import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AnswerNotices } from "@/components/chat/AnswerNotices";

import { makeTurn } from "./tests/chat-thread-fixtures";

function show(over: Record<string, unknown>) {
  const response = { ...makeTurn(1).response, ...over };
  return render(
    <AnswerNotices response={response as never} onOpenCitation={vi.fn()} />,
  );
}

describe("AnswerNotices", () => {
  it("says nothing about a well supported answer", () => {
    expect(show({}).container).toBeEmptyDOMElement();
  });

  it("warns about weak support, but not when the score is unknown", () => {
    const { unmount } = show({
      confidence_category: "low",
      confidence_score: 0.2,
      citation_validation_failed: true,
    });
    expect(screen.getByText(/only weakly/)).toBeInTheDocument();
    expect(screen.queryByText(/could be matched/)).toBeNull();
    unmount();
    const old = show({ confidence_category: "low", confidence_score: 0 });
    expect(old.container).toBeEmptyDOMElement();
  });

  it("warns when a source could not be matched to the answer", () => {
    show({ citation_validation_failed: true });
    expect(screen.getByText(/could be matched/)).toBeInTheDocument();
  });

  it("names at most three files that may be out of date, each once", () => {
    const old = (id: string, flag: string) => ({
      document_id: id,
      chunk_id: id,
      filename: `${id}.pdf`,
      [flag]: true,
    });
    show({
      citations: [
        old("a", "doc_stale_warning"),
        old("a", "doc_stale_warning"),
        old("b", "doc_expired_warning"),
        old("c", "doc_is_excluded_status"),
        old("d", "doc_stale_warning"),
      ],
    });
    expect(screen.getByText(/may be out of date:/)).toHaveTextContent(
      /: a\.pdf · b\.pdf · c\.pdf$/,
    );
  });

  it("names the newer version of a file, and that file only once", () => {
    show({
      citations: [
        { document_id: "old", filename: "v1.pdf", doc_stale_warning: true },
      ],
      trust_metadata: {
        related_sources: {
          sources: [],
          outdated: [
            {
              document_id: "old",
              filename: "v1.pdf",
              current_document_id: "new",
              current_filename: "v2.pdf",
              removed: false,
            },
          ],
        },
      },
    });
    expect(screen.getByRole("link", { name: "v2.pdf" })).toBeInTheDocument();
    expect(screen.queryByText(/may be out of date:/)).toBeNull();
  });
});
