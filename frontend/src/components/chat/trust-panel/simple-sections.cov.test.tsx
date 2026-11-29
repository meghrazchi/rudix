import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { GraphRagSection } from "@/components/chat/trust-panel/GraphRagSection";
import { ModelSection } from "@/components/chat/trust-panel/ModelSection";
import { QueryInterpretationSection } from "@/components/chat/trust-panel/QueryInterpretationSection";
import { RetrievalMethodSection } from "@/components/chat/trust-panel/RetrievalMethodSection";
import { VerificationSection } from "@/components/chat/trust-panel/VerificationSection";
import { renderWithProviders } from "@/test/render";

describe("ModelSection", () => {
  it("renders only the always-visible rows for a bare debug record", () => {
    renderWithProviders(<ModelSection debug={{} as never} />);
    expect(screen.getByText("Model")).toBeInTheDocument();
    expect(screen.queryByText("Provider")).not.toBeInTheDocument();
    expect(screen.queryByText("Prompt template")).not.toBeInTheDocument();
    expect(screen.queryByText("Fallback from")).not.toBeInTheDocument();
    expect(screen.queryByText("Detected language")).not.toBeInTheDocument();
  });

  it("renders template with version, fallback details and languages", () => {
    renderWithProviders(
      <ModelSection
        debug={
          {
            llm_provider: "openai",
            llm_model: "gpt",
            embedding_model: "emb",
            prompt_template_key: "qa",
            prompt_template_version: 3,
            fallback_used: true,
            fallback_from: "gpt",
            fallback_to: "local",
            fallback_reason: "timeout",
            detected_language: "de",
            answer_language_used: "en",
          } as never
        }
      />,
    );
    expect(screen.getByText("qa v3")).toBeInTheDocument();
    expect(screen.getByText("openai")).toBeInTheDocument();
    expect(screen.getByText("emb")).toBeInTheDocument();
    expect(screen.getByText("Fallback from").nextSibling).toHaveTextContent(
      "gpt",
    );
    expect(screen.getByText("local")).toBeInTheDocument();
    expect(screen.getByText("timeout")).toBeInTheDocument();
    expect(screen.getByText("de")).toBeInTheDocument();
    expect(screen.getByText("Answer language").nextSibling).toHaveTextContent(
      "en",
    );
  });

  it("shows the bare template key and the primary fallback label", () => {
    renderWithProviders(
      <ModelSection
        debug={
          {
            prompt_template_key: "qa",
            fallback_used: true,
          } as never
        }
      />,
    );
    expect(screen.getByText("qa")).toBeInTheDocument();
    expect(screen.getByText("primary")).toBeInTheDocument();
    expect(screen.queryByText("Fallback to")).not.toBeInTheDocument();
    expect(screen.queryByText("Fallback reason")).not.toBeInTheDocument();
  });
});

describe("RetrievalMethodSection", () => {
  const method = (overrides: Record<string, unknown>) =>
    ({
      method: "hybrid",
      method_label: "Hybrid search",
      override_applied: false,
      override_source: null,
      ...overrides,
    }) as never;

  it("renders nothing for null, vector and auto_fallback", () => {
    for (const value of [
      null,
      method({ method: "vector" }),
      method({ method: "auto_fallback" }),
    ]) {
      const { container, unmount } = renderWithProviders(
        <RetrievalMethodSection retrievalMethod={value} />,
      );
      expect(container).toBeEmptyDOMElement();
      unmount();
    }
  });

  it("renders auto-selected, user override and admin override", () => {
    const { rerender } = renderWithProviders(
      <RetrievalMethodSection retrievalMethod={method({})} />,
    );
    expect(screen.getByText("Hybrid search")).toBeInTheDocument();
    expect(screen.getByText("Auto-selected")).toBeInTheDocument();
    expect(screen.queryByText("Override")).not.toBeInTheDocument();
    rerender(
      <RetrievalMethodSection
        retrievalMethod={method({
          override_applied: true,
          override_source: "user",
        })}
      />,
    );
    expect(screen.getByText("User-specified")).toBeInTheDocument();
    expect(screen.queryByText("Auto-selected")).not.toBeInTheDocument();
    rerender(
      <RetrievalMethodSection
        retrievalMethod={method({
          override_applied: true,
          override_source: "admin",
        })}
      />,
    );
    expect(screen.getByText("Admin profile")).toBeInTheDocument();
  });
});

describe("GraphRagSection", () => {
  it("shows the default message or the provided reason when unavailable", () => {
    const { rerender } = renderWithProviders(
      <GraphRagSection debug={{ graph_context_unavailable: true } as never} />,
    );
    expect(screen.getByText("Graph context unavailable.")).toBeInTheDocument();
    rerender(
      <GraphRagSection
        debug={
          {
            graph_context_unavailable: true,
            graph_context_reason: "Neo4j offline",
          } as never
        }
      />,
    );
    expect(screen.getByText("Neo4j offline")).toBeInTheDocument();
  });

  it("defaults counts to zero with null debug and no relation types", () => {
    renderWithProviders(<GraphRagSection debug={null} />);
    expect(screen.getAllByText("0")).toHaveLength(3);
    expect(screen.queryByText("Max hops")).not.toBeInTheDocument();
    expect(screen.queryByText("Relation types")).not.toBeInTheDocument();
  });

  it("renders counts, hops and relation types", () => {
    renderWithProviders(
      <GraphRagSection
        debug={
          {
            graph_seed_entity_count: 2,
            graph_related_entity_count: 5,
            graph_chunk_count: 7,
            graph_max_hops_used: 3,
            graph_relation_types_used: ["WORKS_AT", "OWNS"],
          } as never
        }
      />,
    );
    expect(screen.getByText("5")).toBeInTheDocument();
    expect(screen.getByText("7")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("WORKS_AT, OWNS")).toBeInTheDocument();
  });
});

describe("QueryInterpretationSection", () => {
  const record = (overrides: Record<string, unknown>) =>
    ({
      intent_label: "Lookup",
      retrieval_strategy: "dense",
      complexity: "simple",
      rewrite_preview_enabled: true,
      rewritten_query_preview: null,
      sub_queries: [],
      ...overrides,
    }) as never;

  it("shows the disabled notice when rewrite preview is off", () => {
    renderWithProviders(
      <QueryInterpretationSection
        queryInterpretation={record({ rewrite_preview_enabled: false })}
      />,
    );
    expect(
      screen.getByText("Rewrite preview is disabled by organization policy."),
    ).toBeInTheDocument();
    expect(screen.getByText("Lookup")).toBeInTheDocument();
    expect(screen.getByText("dense")).toBeInTheDocument();
    expect(screen.getByText("simple")).toBeInTheDocument();
  });

  it("shows neither preview block when both are empty", () => {
    renderWithProviders(
      <QueryInterpretationSection queryInterpretation={record({})} />,
    );
    expect(screen.queryByText("Rewrite preview")).not.toBeInTheDocument();
    expect(screen.queryByText("Sub-queries")).not.toBeInTheDocument();
  });

  it("shows the rewrite and sub-queries", () => {
    renderWithProviders(
      <QueryInterpretationSection
        queryInterpretation={record({
          complexity: "multi_part",
          rewritten_query_preview: "better query",
          sub_queries: ["first", "second"],
        })}
      />,
    );
    expect(screen.getByText("better query")).toBeInTheDocument();
    expect(screen.getByText("first")).toBeInTheDocument();
    expect(screen.getByText("second")).toBeInTheDocument();
    expect(screen.getByText("multi-part")).toBeInTheDocument();
  });
});

describe("VerificationSection", () => {
  it("renders just the title with null debug", () => {
    renderWithProviders(<VerificationSection debug={null} />);
    expect(screen.getByText("Verification")).toBeInTheDocument();
    expect(screen.queryByText("Verdict")).not.toBeInTheDocument();
    expect(screen.queryByText("Claims checked")).not.toBeInTheDocument();
  });

  it("renders verdict, score, claim counts and model", () => {
    renderWithProviders(
      <VerificationSection
        debug={
          {
            grounded_verification_verdict: "pass",
            grounded_verification_score: 0.5,
            grounded_verification_claim_count: 4,
            grounded_verification_supported_count: 3,
            grounded_verification_unsupported_count: 1,
            grounded_verification_removed_count: 2,
            grounded_verification_model: "verifier-1",
          } as never
        }
      />,
    );
    expect(screen.getByText("pass")).toBeInTheDocument();
    expect(screen.getByText("0.500")).toBeInTheDocument();
    expect(screen.getByText("Unsupported").nextSibling).toHaveTextContent("1");
    expect(screen.getByText("Removed").nextSibling).toHaveTextContent("2");
    expect(screen.getByText("Supported").nextSibling).toHaveTextContent("3");
    expect(screen.getByText("verifier-1")).toBeInTheDocument();
  });

  it("defaults supported to zero and hides zero unsupported/removed", () => {
    renderWithProviders(
      <VerificationSection
        debug={{ grounded_verification_claim_count: 2 } as never}
      />,
    );
    expect(screen.getByText("Supported").nextSibling).toHaveTextContent("0");
    expect(screen.queryByText("Unsupported")).not.toBeInTheDocument();
    expect(screen.queryByText("Removed")).not.toBeInTheDocument();
    expect(screen.queryByText("Score")).not.toBeInTheDocument();
  });
});
