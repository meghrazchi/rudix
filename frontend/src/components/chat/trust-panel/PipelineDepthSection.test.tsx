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
        decision: "skipped",
        reason: "no_source_disagreement",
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
    expect(screen.getByText("Skipped — sources agree")).toBeInTheDocument();
  });

  it("falls back to zero for a cap without a number", () => {
    renderWithProviders(
      <PipelineDepthSection
        pipelineDepth={depth({
          decisions: [
            {
              stage: "query_decomposition",
              decision: "capped",
              reason: "moderate_question",
              max_sub_queries: null,
              signals: [],
            },
          ],
        })}
      />,
    );
    expect(
      screen.getByText("Limited to 0 — moderate question"),
    ).toBeInTheDocument();
  });
});
