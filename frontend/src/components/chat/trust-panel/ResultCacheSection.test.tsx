import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ResultCacheSection } from "@/components/chat/trust-panel/ResultCacheSection";
import type { ResultCacheRecord } from "@/lib/api/trust_metadata";
import { renderWithProviders } from "@/test/render";

function record(overrides: Partial<ResultCacheRecord> = {}): ResultCacheRecord {
  return {
    answer_served_from_cache: true,
    answer_cache_kind: "exact",
    original_generated_at: "2026-12-01T09:30:00Z",
    rewrite_cache_hit: false,
    retrieval_cache_hit: false,
    ...overrides,
  };
}

describe("ResultCacheSection (R12-08)", () => {
  it("renders nothing without a record", () => {
    const { container } = renderWithProviders(
      <ResultCacheSection resultCache={null} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("shows a reused exact answer and when it was generated", () => {
    renderWithProviders(<ResultCacheSection resultCache={record()} />);
    expect(screen.getByTestId("trust-result-cache")).toBeInTheDocument();
    expect(
      screen.getByText("Reused from an earlier identical question"),
    ).toBeInTheDocument();
    expect(screen.getByText("Originally generated")).toBeInTheDocument();
    expect(screen.getByText(/2026/)).toBeInTheDocument();
  });

  it("names a semantic match", () => {
    renderWithProviders(
      <ResultCacheSection
        resultCache={record({ answer_cache_kind: "semantic" })}
      />,
    );
    expect(
      screen.getByText("Reused from a very similar question"),
    ).toBeInTheDocument();
  });

  it("shows reused search and refinement for a generated answer", () => {
    renderWithProviders(
      <ResultCacheSection
        resultCache={record({
          answer_served_from_cache: false,
          answer_cache_kind: null,
          original_generated_at: null,
          rewrite_cache_hit: true,
          retrieval_cache_hit: true,
        })}
      />,
    );
    expect(screen.getByText("Generated for this question")).toBeInTheDocument();
    expect(screen.queryByText("Originally generated")).not.toBeInTheDocument();
    expect(screen.getByText("Document search")).toBeInTheDocument();
    expect(screen.getByText("Question refinement")).toBeInTheDocument();
    expect(screen.getAllByText("Reused recent result")).toHaveLength(2);
  });
});
