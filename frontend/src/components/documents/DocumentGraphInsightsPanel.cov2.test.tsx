import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentGraphInsightsPanel } from "@/components/documents/DocumentGraphInsightsPanel";
import { ApiClientError } from "@/lib/api/errors";

const getDocumentGraphInsights = vi.fn();

vi.mock("@/lib/api/graph", () => ({
  getDocumentGraphInsights: (...a: unknown[]) => getDocumentGraphInsights(...a),
}));

type Status =
  | "pending"
  | "extracting"
  | "completed"
  | "failed"
  | "skipped"
  | null
  | undefined;

function renderPanel(
  status: Status,
  extra: {
    canReindex?: boolean;
    isReindexPending?: boolean;
    onReindexGraph?: () => void;
  } = {},
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <DocumentGraphInsightsPanel
        documentId="doc/1"
        graphExtractionStatus={status}
        canReindex={extra.canReindex ?? false}
        isReindexPending={extra.isReindexPending ?? false}
        onReindexGraph={extra.onReindexGraph ?? vi.fn()}
      />
    </QueryClientProvider>,
  );
}

const entity = (id: string, type: string | null, extra = {}) => ({
  entity_id: id,
  entity_type: type,
  canonical_name: `Name ${id}`,
  confidence: 0.5,
  evidence_count: 1,
  ...extra,
});

function insights(overrides: Record<string, unknown> = {}) {
  return {
    entity_count: 2,
    relation_count: 1,
    avg_confidence: null,
    entities_by_type: { Person: 1, Org: 1 },
    top_entities: [entity("e1", "Person"), entity("e2", "Org")],
    recent_evidence: [],
    extraction_runs: [],
    last_run_at: null,
    ...overrides,
  };
}

beforeEach(() => {
  getDocumentGraphInsights.mockReset();
});

describe("DocumentGraphInsightsPanel status states", () => {
  it("reports an unconfigured extraction for missing status", () => {
    renderPanel(null);
    expect(
      screen.getByText(/Graph extraction has not been configured/),
    ).toBeInTheDocument();
    expect(getDocumentGraphInsights).not.toHaveBeenCalled();
  });

  it("shows a queued message for pending", () => {
    renderPanel("pending");
    expect(screen.getByText("Graph extraction is queued…")).toBeInTheDocument();
  });

  it("shows an in-progress message for extracting", () => {
    renderPanel("extracting");
    expect(
      screen.getByText("Graph extraction is in progress…"),
    ).toBeInTheDocument();
  });

  it("shows a loading state while insights load", () => {
    getDocumentGraphInsights.mockReturnValue(new Promise(() => undefined));
    renderPanel("completed");
    expect(screen.getByText("Loading graph insights…")).toBeInTheDocument();
  });

  it("shows an unavailable notice on a 503", async () => {
    getDocumentGraphInsights.mockRejectedValue(
      new ApiClientError({ message: "down", status: 503 } as never),
    );
    renderPanel("completed");
    expect(
      await screen.findByTestId("graph-insights-unavailable"),
    ).toHaveTextContent("Enterprise Graph unavailable");
  });

  it("shows an error with retry for other failures", async () => {
    getDocumentGraphInsights.mockRejectedValueOnce(new Error("kaput"));
    renderPanel("completed");
    const retry = await screen.findByRole("button", {
      name: /retry|try again/i,
    });
    getDocumentGraphInsights.mockResolvedValue(insights());
    fireEvent.click(retry);
    expect(await screen.findByText("Entities by type")).toBeInTheDocument();
    expect(getDocumentGraphInsights).toHaveBeenCalledTimes(2);
  });
});

describe("DocumentGraphInsightsPanel data", () => {
  it("renders stats with empty confidence and last run placeholders", async () => {
    getDocumentGraphInsights.mockResolvedValue(insights());
    renderPanel("completed");
    expect(await screen.findByText("Entities by type")).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText("Evidence snippets")).toBeNull();
    expect(screen.queryByText("Extraction run history")).toBeNull();
    expect(screen.queryByRole("button", { name: /Re-run graph/ })).toBeNull();
    expect(getDocumentGraphInsights).toHaveBeenCalledWith("doc/1");
  });

  it("shows average confidence, last run and groups sorted by count", async () => {
    getDocumentGraphInsights.mockResolvedValue(
      insights({
        avg_confidence: 0.834,
        last_run_at: "2026-06-14T10:01:30Z",
        entities_by_type: { Small: 1, Big: 3 },
        top_entities: [
          entity("a", "Big", { confidence: null }),
          entity("b", "Big"),
          entity("c", "Big"),
          entity("d", "Small"),
          entity("u", null),
        ],
      }),
    );
    renderPanel("completed");
    expect(await screen.findByText("83%")).toBeInTheDocument();
    const badges = screen
      .getAllByText(/^(Big|Small)$/)
      .map((n) => n.textContent);
    expect(badges).toEqual(["Big", "Small"]);
    const link = screen.getByRole("link", { name: "Name a" });
    expect(link).toHaveAttribute(
      "href",
      "/graph/entities/a?back=%2Fdocuments%2Fdoc%2F1",
    );
  });

  it("limits each entity group to eight and counts the rest", async () => {
    const many = Array.from({ length: 10 }, (_, i) =>
      entity(`m${i}`, "Person"),
    );
    getDocumentGraphInsights.mockResolvedValue(
      insights({ entities_by_type: { Person: 10 }, top_entities: many }),
    );
    renderPanel("completed");
    expect(await screen.findByText("+2 more")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Name m9" })).toBeNull();
  });

  it("renders evidence cards with excerpts, truncation and fallbacks", async () => {
    const long = "x".repeat(300);
    getDocumentGraphInsights.mockResolvedValue(
      insights({
        recent_evidence: [
          {
            chunk_id: "c 1",
            source_document_id: "doc/1",
            page_number: 3,
            confidence: 0.9,
            evidence_text: "from evidence",
            citation_text: long,
            citation_reference: "Ref A",
          },
          {
            chunk_id: "c2",
            source_document_id: "doc/1",
            page_number: null,
            confidence: null,
            evidence_text: "plain evidence",
            citation_text: null,
            citation_reference: null,
          },
          {
            chunk_id: "c3",
            source_document_id: "doc/1",
            page_number: null,
            confidence: null,
            evidence_text: null,
            citation_text: null,
            citation_reference: null,
          },
        ],
      }),
    );
    renderPanel("completed");
    expect(await screen.findByText("Evidence snippets")).toBeInTheDocument();
    expect(screen.getByText(`${"x".repeat(280)}…`)).toBeInTheDocument();
    expect(screen.getByText("plain evidence")).toBeInTheDocument();
    expect(screen.getByText("No excerpt available")).toBeInTheDocument();
    expect(screen.getByText("Page 3")).toBeInTheDocument();
    expect(screen.getByText("Confidence 90%")).toBeInTheDocument();
    expect(screen.getByText("Ref A")).toBeInTheDocument();
    const links = screen.getAllByRole("link", { name: "View chunk" });
    expect(links[0]).toHaveAttribute(
      "href",
      "/documents/doc%2F1?chunk_id=c%201",
    );
  });

  it("shows empty states for no entities by extraction outcome", async () => {
    getDocumentGraphInsights.mockResolvedValue(
      insights({ entity_count: 0, entities_by_type: {}, top_entities: [] }),
    );
    const view = renderPanel("completed");
    expect(
      await screen.findByText("No entities were found in this document."),
    ).toBeInTheDocument();
    view.unmount();

    renderPanel("failed");
    expect(
      await screen.findByText("Graph extraction failed. Re-run to retry."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Last extraction failed — see run history below."),
    ).toBeInTheDocument();
  });

  it("renders run history rows for every status", async () => {
    getDocumentGraphInsights.mockResolvedValue(
      insights({
        extraction_runs: [
          {
            run_id: "r1",
            status: "completed",
            strategy: "llm",
            entity_count: 4,
            error: null,
            created_at: "2026-06-14T10:00:00Z",
            updated_at: null,
          },
          {
            run_id: "r2",
            status: "running",
            strategy: null,
            entity_count: null,
            error: null,
            created_at: null,
            updated_at: null,
          },
          {
            run_id: "r3",
            status: "failed",
            strategy: null,
            entity_count: null,
            error: "model timeout",
            created_at: "2026-06-13T10:00:00Z",
            updated_at: "2026-06-13T10:05:00Z",
          },
          {
            run_id: "r4",
            status: "queued",
            strategy: null,
            entity_count: null,
            error: null,
            created_at: "2026-06-12T10:00:00Z",
            updated_at: null,
          },
        ],
      }),
    );
    renderPanel("completed");
    expect(
      await screen.findByText("Extraction run history"),
    ).toBeInTheDocument();
    expect(screen.getByText("4 entities")).toBeInTheDocument();
    expect(screen.getByText("llm")).toBeInTheDocument();
    expect(screen.getByText("model timeout")).toHaveAttribute(
      "title",
      "model timeout",
    );
    expect(screen.getByText("completed")).toHaveClass("bg-emerald-100");
    expect(screen.getByText("running")).toHaveClass("bg-blue-100");
    expect(screen.getByText("failed")).toHaveClass("bg-rose-100");
    expect(screen.getByText("queued")).toHaveClass("bg-slate-100");
  });

  it("falls back to the raw date when formatting fails", async () => {
    const spy = vi.spyOn(Intl, "DateTimeFormat").mockImplementation(() => {
      throw new Error("no intl");
    });
    getDocumentGraphInsights.mockResolvedValue(
      insights({ last_run_at: "raw-timestamp" }),
    );
    renderPanel("completed");
    expect(await screen.findByText("raw-timestamp")).toBeInTheDocument();
    spy.mockRestore();
  });
});

describe("DocumentGraphInsightsPanel reindex", () => {
  it("triggers a re-run and disables the button while pending", async () => {
    getDocumentGraphInsights.mockResolvedValue(insights());
    const onReindexGraph = vi.fn();
    const view = renderPanel("completed", { canReindex: true, onReindexGraph });
    const button = await screen.findByRole("button", {
      name: "Re-run graph extraction",
    });
    fireEvent.click(button);
    expect(onReindexGraph).toHaveBeenCalledTimes(1);
    view.unmount();

    renderPanel("completed", { canReindex: true, isReindexPending: true });
    const pending = await screen.findByRole("button", {
      name: "Re-run graph extraction",
    });
    expect(pending).toBeDisabled();
    expect(pending).toHaveTextContent("Queueing…");
  });
});
