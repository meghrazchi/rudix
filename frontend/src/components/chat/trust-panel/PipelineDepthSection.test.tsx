import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PipelineDepthSection } from "@/components/chat/trust-panel/PipelineDepthSection";
import type { PipelineDepthRecord } from "@/lib/api/trust_metadata";
import { renderWithProviders } from "@/test/render";

function depth(
  overrides: Partial<PipelineDepthRecord> = {},
): PipelineDepthRecord {
  return {
    question_complexity: "moderate",
    complexity_signals: ["conjunction"],
    decisions: [
      {
        stage: "query_rewriting",
        decision: "ran",
        reason: "moderate_question",
        max_sub_queries: 2,
        signals: [],
      },
      {
        stage: "query_decomposition",
        decision: "capped",
        reason: "moderate_question",
        max_sub_queries: 2,
        signals: [],
      },
      {
        stage: "grounded_verification",
        decision: "skipped",
        reason: "confident_answer",
        signals: [],
      },
      {
        stage: "conflict_detection",
        decision: "capped",
        reason: "no_source_disagreement",
        max_sub_queries: null,
        signals: [],
      },
    ],
    ...overrides,
  };
}

describe("PipelineDepthSection (R12-07)", () => {
  it("renders nothing without a record or without decisions", () => {
    const a = renderWithProviders(
      <PipelineDepthSection pipelineDepth={null} />,
    );
    expect(a.container).toBeEmptyDOMElement();
    const b = renderWithProviders(
      <PipelineDepthSection pipelineDepth={depth({ decisions: [] })} />,
    );
    expect(b.container).toBeEmptyDOMElement();
  });

  it("explains which checks ran, were skipped, or were limited", () => {
    renderWithProviders(<PipelineDepthSection pipelineDepth={depth()} />);
    expect(screen.getByText("Checks for this question")).toBeInTheDocument();
    expect(screen.getByText("Moderate")).toBeInTheDocument();
    expect(screen.getByText("Question refinement")).toBeInTheDocument();
    expect(screen.getByText("Ran — moderate question")).toBeInTheDocument();
    expect(
      screen.getByText("Limited to 2 — moderate question"),
    ).toBeInTheDocument();
    expect(screen.getByText("Claim check")).toBeInTheDocument();
    expect(screen.getByText("Skipped — high confidence")).toBeInTheDocument();
    // A cap without a number falls back to zero.
    expect(
      screen.getByText("Limited to 0 — sources agree"),
    ).toBeInTheDocument();
  });
});
