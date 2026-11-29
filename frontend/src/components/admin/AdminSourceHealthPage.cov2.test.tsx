import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSourceHealthPage } from "@/components/admin/AdminSourceHealthPage";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  summary: vi.fn(),
  charts: vi.fn(),
  list: vi.fn(),
  detail: vi.fn(),
  exportCsv: vi.fn(),
  reindex: vi.fn(),
  ocr: vi.fn(),
  trust: vi.fn(),
  updateCollection: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: { userId: "u", role: m.role, organizationId: "o" },
    },
  }),
}));

vi.mock("@/lib/use-permissions", () => ({
  useEffectivePermissions: () => ({
    isLoading: false,
    hasAnyPermission: () => true,
    hasAllPermissions: () => true,
    hasPermission: () => true,
  }),
}));

vi.mock("@/components/admin/AdminBarChartsLazy", () => ({
  HorizontalBarChart: ({
    data,
  }: {
    data: Array<{ label: string; value: number }>;
  }) => (
    <ul data-testid="chart">
      {data.map((d) => (
        <li key={d.label}>{`${d.label}=${d.value}`}</li>
      ))}
    </ul>
  ),
}));

vi.mock("@/lib/api/source-health", () => ({
  getSourceHealthSummary: () => m.summary(),
  getSourceHealthCharts: () => m.charts(),
  listSourceHealth: (q: unknown) => m.list(q),
  getSourceHealthError: (t: string, id: string) => m.detail(t, id),
  exportSourceHealth: (q: unknown) => m.exportCsv(q),
}));
vi.mock("@/lib/api/documents", () => ({
  reindexDocument: (id: string) => m.reindex(id),
  retryDocumentOcr: (id: string) => m.ocr(id),
  updateDocumentTrustStatus: (id: string, p: unknown) => m.trust(id, p),
}));
vi.mock("@/lib/api/collections", () => ({
  updateCollection: (id: string, p: unknown) => m.updateCollection(id, p),
}));

const summary = {
  total_sources: 5,
  indexed: 3,
  failed_indexing: 1,
  pending: 1,
  ocr_required: 1,
  ocr_low_confidence: 1,
  table_extraction_warnings: 0,
  missing_metadata: 0,
  stale: 0,
  deprecated: 0,
  expired: 0,
  unreviewed: 0,
  needs_review: 0,
  generated_at: "2026-08-19T00:00:00Z",
};

const charts = {
  status_distribution: [{ status: "indexed", count: 3 }],
  indexing_failures: [{ date: "2026-08-01", failed_count: 2 }],
  stale_by_collection: [
    { collection_id: null, collection_name: "Policies", stale_count: 4 },
  ],
  ocr_quality_distribution: [{ ocr_quality_status: "low", count: 1 }],
  review_needs_by_owner: [
    { owner_id: "o", owner_name: "Ada", needs_review_count: 2 },
  ],
  connector_freshness: [
    {
      connector_id: "c",
      connector_name: "Drive",
      days_since_last_sync: null,
    },
  ],
  generated_at: "2026-08-19T00:00:00Z",
};

function row(over: Record<string, unknown> = {}) {
  return {
    source_type: "file",
    source_id: "doc-1",
    source_name: "handbook.pdf",
    connector_name: null,
    collection_name: null,
    owner_id: "user-1",
    owner_name: null,
    status: "indexed",
    last_indexed_at: null,
    last_updated_at: "not-a-date",
    freshness: "fresh",
    trust_status: null,
    ocr_quality: null,
    review_status: null,
    missing_metadata: false,
    available_actions: [],
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminSourceHealthPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.role = "admin";
  m.summary.mockResolvedValue(summary);
  m.charts.mockResolvedValue(charts);
  m.list.mockResolvedValue({ rows: [row()], total: 1, page: 1, page_size: 25 });
});

describe("AdminSourceHealthPage cov2", () => {
  it("renders chart datasets and tone badges for varied rows", async () => {
    m.list.mockResolvedValue({
      rows: [
        row({
          source_id: "a",
          source_name: "A",
          status: "failed",
          freshness: "expired",
          ocr_quality: "low",
          connector_name: "Drive",
          collection_name: "Col",
          owner_name: "Bob",
          review_status: "trusted",
          missing_metadata: true,
          last_indexed_at: "2026-08-01T00:00:00Z",
        }),
        row({
          source_id: "b",
          source_name: "B",
          status: "processing",
          freshness: "stale",
          ocr_quality: "medium",
        }),
        row({ source_id: "c", source_name: "C", ocr_quality: "high" }),
        row({
          source_id: "d",
          source_name: "D",
          status: "weird",
          ocr_quality: "not_required",
        }),
      ],
      total: 4,
      page: 1,
      page_size: 25,
    });
    renderPage();
    await screen.findByText("A");
    const table = screen.getByRole("table");
    expect(screen.getAllByTestId("chart")).toHaveLength(5);
    expect(screen.getByText("No data yet.")).toBeInTheDocument();
    expect(screen.getByText("08-01=2")).toBeInTheDocument();
    expect(screen.getByText("Policies=4")).toBeInTheDocument();
    expect(screen.getByText("Drive", { selector: "p" })).toBeInTheDocument();
    expect(within(table).getByText("failed")).toHaveClass("bg-rose-100");
    expect(within(table).getByText("processing")).toHaveClass("bg-amber-100");
    expect(within(table).getByText("weird")).toHaveClass("bg-slate-100");
    expect(within(table).getByText("expired")).toHaveClass("bg-rose-100");
    expect(within(table).getByText("stale")).toHaveClass("bg-amber-100");
    expect(within(table).getByText("medium")).toHaveClass("bg-amber-100");
    expect(within(table).getByText("high")).toHaveClass("bg-emerald-100");
    expect(within(table).getByText("low")).toHaveClass("bg-rose-100");
    expect(screen.getAllByText("Missing metadata").length).toBeGreaterThan(0);
    expect(screen.getAllByText("not-a-date")).toHaveLength(4);
  });

  it("shows empty chart placeholders when no values", async () => {
    m.charts.mockResolvedValue({
      ...charts,
      status_distribution: [],
      indexing_failures: [],
      stale_by_collection: [],
      ocr_quality_distribution: [],
      review_needs_by_owner: [],
      connector_freshness: [],
    });
    renderPage();
    await screen.findAllByText("No data yet.");
    expect(screen.getAllByText("No data yet.")).toHaveLength(6);
  });

  it("shows empty list and list error with retry", async () => {
    m.list.mockResolvedValueOnce({
      rows: [],
      total: 0,
      page: 1,
      page_size: 25,
    });
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("No sources match the current filters.");
    m.list.mockRejectedValueOnce(new Error("boom"));
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    const retry = await screen.findByRole("button", {
      name: /retry|try again/i,
    });
    m.list.mockResolvedValue({
      rows: [row()],
      total: 1,
      page: 1,
      page_size: 25,
    });
    await user.click(retry);
    await screen.findByText("handbook.pdf");
  });

  it("passes filters into the list query and resets page", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({
      rows: [row()],
      total: 60,
      page: 1,
      page_size: 25,
    });
    renderPage();
    await screen.findByText("handbook.pdf");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ page: 2 }),
      ),
    );
    expect(screen.getByText("60 total — page 2 of 3")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Prev" }));
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ page: 1 }),
      ),
    );

    await user.selectOptions(screen.getByLabelText("Source type"), "connector");
    await user.selectOptions(screen.getByLabelText("Freshness"), "stale");
    await user.selectOptions(screen.getByLabelText("OCR quality"), "low");
    await user.selectOptions(screen.getByLabelText("Review status"), "stale");
    await user.selectOptions(screen.getByLabelText("Graph-backed"), "yes");
    await user.click(screen.getByLabelText("Missing metadata only"));
    await user.type(screen.getByLabelText("Search"), " foo ");
    await user.type(screen.getByLabelText("Status"), "failed");
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith({
        page: 1,
        page_size: 25,
        source_type: "connector",
        status: "failed",
        freshness: "stale",
        ocr_quality: "low",
        review_status: "stale",
        graph_indexed: "yes",
        missing_metadata: true,
        q: "foo",
      }),
    );
  });

  it("exports csv and reports export failure", async () => {
    const user = userEvent.setup();
    const create = vi.fn(() => "blob:x");
    const revoke = vi.fn();
    Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    m.exportCsv.mockResolvedValueOnce(new Blob(["a"]));
    renderPage();
    await screen.findByText("handbook.pdf");
    await user.click(screen.getByRole("button", { name: "Export" }));
    await waitFor(() => expect(revoke).toHaveBeenCalledWith("blob:x"));
    expect(click).toHaveBeenCalled();

    m.exportCsv.mockRejectedValueOnce(new Error("export down"));
    await user.click(screen.getByRole("button", { name: "Export" }));
    expect(await screen.findByText("export down")).toBeInTheDocument();
    click.mockRestore();
  });

  it("runs row actions and surfaces action errors", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({
      rows: [
        row({
          available_actions: [
            "reindex",
            "ocr_retry",
            "mark_verified",
            "mark_deprecated",
          ],
        }),
        row({
          source_type: "collection",
          source_id: "col-1",
          source_name: "Coll",
          available_actions: ["mark_verified", "mark_deprecated"],
        }),
      ],
      total: 2,
      page: 1,
      page_size: 25,
    });
    m.reindex.mockResolvedValue({});
    m.ocr.mockResolvedValue({});
    m.trust.mockResolvedValue({});
    m.updateCollection.mockResolvedValue({});
    renderPage();
    await screen.findByText("handbook.pdf");

    await user.click(screen.getByRole("button", { name: "Re-index" }));
    await waitFor(() => expect(m.reindex).toHaveBeenCalledWith("doc-1"));
    await user.click(screen.getByRole("button", { name: "Retry OCR" }));
    await waitFor(() => expect(m.ocr).toHaveBeenCalledWith("doc-1"));
    const verify = screen.getAllByRole("button", { name: "Mark verified" });
    const deprecate = screen.getAllByRole("button", {
      name: "Mark deprecated",
    });
    await user.click(verify[0]);
    await waitFor(() =>
      expect(m.trust).toHaveBeenCalledWith("doc-1", {
        trust_status: "verified",
      }),
    );
    await user.click(deprecate[0]);
    await waitFor(() =>
      expect(m.trust).toHaveBeenCalledWith("doc-1", {
        trust_status: "deprecated",
      }),
    );
    await user.click(verify[1]);
    await waitFor(() =>
      expect(m.updateCollection).toHaveBeenCalledWith("col-1", {
        review_status: "trusted",
      }),
    );
    await user.click(deprecate[1]);
    await waitFor(() =>
      expect(m.updateCollection).toHaveBeenCalledWith("col-1", {
        review_status: "archived",
      }),
    );
    const links = screen.getAllByRole("link", { name: "Open" });
    expect(links[0]).toHaveAttribute("href", "/documents/doc-1");
    expect(links[1]).toHaveAttribute("href", "/collections");

    m.reindex.mockRejectedValueOnce(new Error("reindex bad"));
    await user.click(screen.getByRole("button", { name: "Re-index" }));
    await screen.findByText("reindex bad");
    m.ocr.mockRejectedValueOnce(new Error("ocr bad"));
    await user.click(screen.getByRole("button", { name: "Retry OCR" }));
    await waitFor(() => expect(m.ocr).toHaveBeenCalledTimes(2));
    m.trust.mockRejectedValueOnce(new Error("trust bad"));
    await user.click(verify[0]);
    await waitFor(() => expect(m.trust).toHaveBeenCalledTimes(3));
  });

  it("assigns a reviewer for documents and collections, with errors", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({
      rows: [
        row({
          available_actions: ["assign_reviewer"],
          trust_status: "current",
        }),
        row({
          source_type: "collection",
          source_id: "col-1",
          source_name: "Coll",
          owner_id: null,
          available_actions: ["assign_reviewer"],
        }),
      ],
      total: 2,
      page: 1,
      page_size: 25,
    });
    m.trust.mockRejectedValueOnce(new Error("nope"));
    m.trust.mockResolvedValue({});
    m.updateCollection.mockResolvedValue({});
    renderPage();
    await screen.findByText("handbook.pdf");
    const buttons = screen.getAllByRole("button", { name: "Assign reviewer" });
    await user.click(buttons[0]);
    let dialog = screen.getByRole("dialog");
    const input = within(dialog).getByLabelText("Reviewer user ID");
    expect(input).toHaveValue("user-1");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await within(dialog).findByText("nope");
    await user.clear(input);
    await user.type(input, "rev-2");
    await user.type(
      within(dialog).getByLabelText("Review due date"),
      "2026-12-01",
    );
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(m.trust).toHaveBeenLastCalledWith("doc-1", {
        trust_status: "current",
        review_owner_id: "rev-2",
        review_due_date: "2026-12-01",
      }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    await user.click(
      screen.getAllByRole("button", { name: "Assign reviewer" })[1],
    );
    dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(m.updateCollection).toHaveBeenCalledWith("col-1", {
        review_owner_id: null,
        review_due_date: null,
      }),
    );
    await user.click(
      screen.getAllByRole("button", { name: "Assign reviewer" })[0],
    );
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("opens the error drawer for each detail shape", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({
      rows: [row({ available_actions: ["view_error"] })],
      total: 1,
      page: 1,
      page_size: 25,
    });
    m.detail.mockResolvedValueOnce({
      source_name: "handbook.pdf",
      error_message: "Parse crashed",
      extraction_warnings: ["w1"],
      table_warnings: [
        { chunk_id: "c1", page_number: 3, confidence: 0.5, reason: "r" },
        { chunk_id: "c2", page_number: null, confidence: null, reason: "r" },
      ],
    });
    renderPage();
    await screen.findByText("handbook.pdf");
    await user.click(screen.getByRole("button", { name: "View error" }));
    await screen.findByText("Parse crashed");
    expect(m.detail).toHaveBeenCalledWith("file", "doc-1");
    expect(screen.getByText("w1")).toBeInTheDocument();
    expect(screen.getByText("Page 3 — confidence 50%")).toBeInTheDocument();
    expect(screen.getByText("Page — — confidence —%")).toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "Close" })[1]);
    expect(screen.queryByRole("dialog")).toBeNull();

    m.detail.mockResolvedValueOnce({
      source_name: "handbook.pdf",
      error_message: null,
      extraction_warnings: [],
      table_warnings: [],
    });
    await user.click(screen.getByRole("button", { name: "View error" }));
    await screen.findByText("No error details recorded for this source.");
    await user.click(screen.getAllByRole("button", { name: "Close" })[0]);

    m.detail.mockRejectedValueOnce(new Error("detail fail"));
    await user.click(screen.getByRole("button", { name: "View error" }));
    const retry = await screen.findByRole("button", {
      name: /retry|try again/i,
    });
    m.detail.mockResolvedValueOnce({
      source_name: "again",
      error_message: null,
      extraction_warnings: [],
      table_warnings: [],
    });
    await user.click(retry);
    await screen.findByText("again");
  });

  it("omits summary and charts when their queries fail", async () => {
    m.summary.mockRejectedValue(new Error("s"));
    m.charts.mockRejectedValue(new Error("c"));
    renderPage();
    await screen.findByText("handbook.pdf");
    expect(screen.queryByText("Total sources")).toBeNull();
    expect(screen.queryByTestId("chart")).toBeNull();
    expect(screen.queryByText("Loading charts…")).toBeNull();
  });

  it("shows the saving label while a reviewer save is pending", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({
      rows: [row({ available_actions: ["assign_reviewer"] })],
      total: 1,
      page: 1,
      page_size: 25,
    });
    m.trust.mockReturnValue(new Promise(() => {}));
    renderPage();
    await screen.findByText("handbook.pdf");
    await user.click(screen.getByRole("button", { name: "Assign reviewer" }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("defaults the trust status to current when assigning a reviewer", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({
      rows: [row({ available_actions: ["assign_reviewer"], owner_id: null })],
      total: 1,
      page: 1,
      page_size: 25,
    });
    m.trust.mockResolvedValue({});
    renderPage();
    await screen.findByText("handbook.pdf");
    await user.click(screen.getByRole("button", { name: "Assign reviewer" }));
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(m.trust).toHaveBeenCalledWith("doc-1", {
        trust_status: "current",
        review_owner_id: null,
        review_due_date: null,
      }),
    );
  });

  it("restricts non-admin roles", () => {
    m.role = "member";
    renderPage();
    expect(screen.getByText("Admin access restricted")).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
  });
});
