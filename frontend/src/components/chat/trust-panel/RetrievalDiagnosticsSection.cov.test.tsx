import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RetrievalDiagnosticsSection } from "@/components/chat/trust-panel/RetrievalDiagnosticsSection";
import { renderWithProviders } from "@/test/render";

function row(label: string): HTMLElement {
  const el = screen.getByText(label).parentElement;
  if (!el) throw new Error(`no row for ${label}`);
  return el;
}

describe("RetrievalDiagnosticsSection", () => {
  it("renders a minimal record with fallbacks and no optional rows", () => {
    renderWithProviders(
      <RetrievalDiagnosticsSection
        retrievalDiagnostics={
          {
            retrieval_count: 9,
            rerank_applied: false,
            source_scope_mode: "all",
          } as never
        }
        debug={null}
      />,
    );
    expect(screen.getByText("Retrieval Diagnostics")).toBeInTheDocument();
    expect(within(row("Candidates")).getByText("9")).toBeInTheDocument();
    expect(within(row("Selected chunks")).getByText("0")).toBeInTheDocument();
    // search mode falls back to the scope mode
    expect(within(row("Search mode")).getByText("all")).toBeInTheDocument();
    expect(within(row("Rerank score range")).getByText("N/A")).toBeVisible();
    expect(screen.queryByText("Top-k")).not.toBeInTheDocument();
    expect(screen.queryByText("Vector hits")).not.toBeInTheDocument();
    expect(screen.queryByText("Reranker")).not.toBeInTheDocument();
    expect(screen.queryByText("Parent expansion")).not.toBeInTheDocument();
  });

  it("renders the full record, hybrid, rerank fallback and filters", () => {
    renderWithProviders(
      <RetrievalDiagnosticsSection
        retrievalDiagnostics={
          {
            retrieval_candidate_count: 20,
            retrieval_count: 9,
            selected_count: 4,
            top_k: 5,
            search_mode: "hybrid",
            source_scope_mode: "collection",
            source_scope_label: "Handbook",
            retrieval_profile_name: "default",
            retrieval_profile_scope: "org",
            retrieval_profile_source: "admin",
            request_id: "req-1",
            trace_request_id: "trace-1",
            rerank_score_min: 0.1,
            rerank_score_max: 0.9,
            retrieval_filters: ["org", "region"],
            hybrid_retrieval_enabled: true,
            hybrid_vector_hit_count: 7,
            hybrid_keyword_hit_count: 3,
            rerank_applied: true,
            rerank_model: "rr-1",
            rerank_fallback_used: true,
            rerank_fallback_reason: "timeout",
          } as never
        }
        debug={null}
      />,
    );
    expect(within(row("Candidates")).getByText("20")).toBeInTheDocument();
    expect(within(row("Search mode")).getByText("hybrid")).toBeInTheDocument();
    expect(within(row("Top-k")).getByText("5")).toBeInTheDocument();
    expect(within(row("Scope label")).getByText("Handbook")).toBeVisible();
    expect(within(row("Request ID")).getByText("req-1")).toBeVisible();
    expect(within(row("Trace ID")).getByText("trace-1")).toBeVisible();
    expect(
      within(row("Rerank score range")).getByText("0.100 - 0.900"),
    ).toBeVisible();
    expect(screen.getByText("region")).toBeVisible();
    expect(within(row("Vector hits")).getByText("7")).toBeVisible();
    expect(within(row("Keyword hits")).getByText("3")).toBeVisible();
    expect(within(row("Reranker")).getByText("rr-1")).toBeVisible();
    expect(within(row("Rerank fallback")).getByText("timeout")).toBeVisible();
  });

  it("falls back across reranker names and fallback reasons", () => {
    const { rerender } = renderWithProviders(
      <RetrievalDiagnosticsSection
        retrievalDiagnostics={
          {
            retrieval_count: 1,
            hybrid_retrieval_enabled: true,
            rerank_applied: true,
            rerank_provider: "prov",
            rerank_fallback_used: true,
          } as never
        }
        debug={null}
      />,
    );
    expect(within(row("Reranker")).getByText("prov")).toBeVisible();
    expect(within(row("Rerank fallback")).getByText("Yes")).toBeVisible();
    expect(within(row("Vector hits")).getByText("0")).toBeVisible();
    expect(within(row("Keyword hits")).getByText("0")).toBeVisible();
    rerender(
      <RetrievalDiagnosticsSection
        retrievalDiagnostics={
          { retrieval_count: 1, rerank_applied: true } as never
        }
        debug={null}
      />,
    );
    expect(within(row("Reranker")).getByText("Enabled")).toBeVisible();
    expect(screen.queryByText("Rerank fallback")).not.toBeInTheDocument();
  });

  it("renders parent expansion, freshness and OCR debug rows", () => {
    renderWithProviders(
      <RetrievalDiagnosticsSection
        retrievalDiagnostics={
          { retrieval_count: 1, rerank_applied: false } as never
        }
        debug={
          {
            parent_context_expansion_enabled: true,
            parent_context_expanded_count: 2,
            parent_context_tokens_used: 150,
            freshness_filter_enabled: true,
            freshness_boosted_count: 1,
            freshness_excluded_count: 2,
            freshness_stale_count: 3,
            freshness_unreviewed_count: 4,
            freshness_deprecated_count: 5,
            freshness_all_excluded_fallback: true,
            ocr_quality_downranking_enabled: true,
            ocr_low_confidence_chunk_count: 6,
          } as never
        }
      />,
    );
    expect(within(row("Parent expansion")).getByText("2 chunks")).toBeVisible();
    expect(within(row("Parent tokens")).getByText("150")).toBeVisible();
    expect(within(row("Freshness boosted")).getByText("1")).toBeVisible();
    expect(
      within(row("Excluded (deprecated/expired)")).getByText("2"),
    ).toBeVisible();
    expect(within(row("Stale sources")).getByText("3")).toBeVisible();
    expect(within(row("Unreviewed sources")).getByText("4")).toBeVisible();
    expect(within(row("Deprecated sources")).getByText("5")).toBeVisible();
    expect(within(row("All-excluded fallback")).getByText("Yes")).toBeVisible();
    expect(within(row("OCR low-conf chunks")).getByText("6")).toBeVisible();
  });

  it("hides zero-valued debug counters", () => {
    renderWithProviders(
      <RetrievalDiagnosticsSection
        retrievalDiagnostics={
          { retrieval_count: 1, rerank_applied: false } as never
        }
        debug={
          {
            parent_context_expansion_enabled: true,
            freshness_filter_enabled: true,
            ocr_quality_downranking_enabled: true,
          } as never
        }
      />,
    );
    expect(within(row("Parent expansion")).getByText("0 chunks")).toBeVisible();
    for (const label of [
      "Parent tokens",
      "Freshness boosted",
      "Excluded (deprecated/expired)",
      "Stale sources",
      "Unreviewed sources",
      "Deprecated sources",
      "All-excluded fallback",
      "OCR low-conf chunks",
    ]) {
      expect(screen.queryByText(label)).not.toBeInTheDocument();
    }
  });
});
