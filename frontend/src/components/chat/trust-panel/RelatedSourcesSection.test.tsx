import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RelatedSourcesSection } from "@/components/chat/trust-panel/RelatedSourcesSection";
import type { RelatedSourcesRecord } from "@/lib/api/trust_metadata";
import { renderWithProviders } from "@/test/render";

function record(
  over: Partial<RelatedSourcesRecord> = {},
): RelatedSourcesRecord {
  return {
    applied: true,
    unavailable: false,
    added_chunk_count: 0,
    copies_removed_count: 0,
    superseded_document_ids: [],
    injection_dropped_count: 0,
    sources: [],
    ...over,
  };
}

describe("RelatedSourcesSection", () => {
  it("renders nothing when the expansion did not run", () => {
    const { container } = renderWithProviders(
      <RelatedSourcesSection relatedSources={null} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the unavailable note", () => {
    renderWithProviders(
      <RelatedSourcesSection
        relatedSources={record({ applied: false, unavailable: true })}
      />,
    );
    expect(screen.getByText("Related sources")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Related documents could not be checked for this answer.",
      ),
    ).toBeInTheDocument();
  });

  it("shows that nothing was added", () => {
    renderWithProviders(<RelatedSourcesSection relatedSources={record()} />);
    expect(
      screen.getByText("No related documents were added."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Passages added")).not.toBeInTheDocument();
  });

  it("lists sources with reasons and the stats", () => {
    renderWithProviders(
      <RelatedSourcesSection
        relatedSources={record({
          added_chunk_count: 3,
          copies_removed_count: 2,
          superseded_document_ids: ["old-1"],
          injection_dropped_count: 1,
          sources: [
            {
              document_id: "new 1",
              filename: "policy-v2.pdf",
              related_to_document_id: "old-1",
              relation_type: "SUPERSEDES",
              reason: "supersedes",
              chunk_ids: ["c1"],
              successor: true,
            },
            {
              document_id: "ref-1",
              filename: "appendix.pdf",
              related_to_document_id: "old-1",
              relation_type: "OTHER",
              reason: "not_a_known_code",
              chunk_ids: [],
              successor: false,
            },
          ],
        })}
      />,
    );
    const link = screen.getByRole("link", { name: "policy-v2.pdf" });
    expect(link).toHaveAttribute("href", "/documents/new%201");
    expect(screen.getByText("Supersedes")).toBeInTheDocument();
    expect(screen.getByText("Related")).toBeInTheDocument();
    expect(screen.getByText("Passages added")).toBeInTheDocument();
    expect(screen.getByText("Repeated copies left out")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(
      screen.getByText("Sources with a newer replacement"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Passages left out for safety"),
    ).toBeInTheDocument();
  });
});
