import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSourceHealthPage } from "@/components/admin/AdminSourceHealthPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  role: "admin",
  permissions: new Set<string>(),
  summary: vi.fn(),
  charts: vi.fn(),
  list: vi.fn(),
  problem: vi.fn(),
  exportCsv: vi.fn(),
  save: vi.fn(),
  reindex: vi.fn(),
  ocr: vi.fn(),
  trust: vi.fn(),
  collection: vi.fn(),
  people: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: { session: { role: m.role } } }),
}));
vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({
    hasPermission: (name: string) => m.permissions.has(name),
  }),
}));
vi.mock("@/lib/api/source-health", () => ({
  getSourceHealthSummary: () => m.summary(),
  getSourceHealthCharts: () => m.charts(),
  listSourceHealth: (query: unknown) => m.list(query),
  getSourceHealthError: (...args: unknown[]) => m.problem(...args),
  exportSourceHealth: (query: unknown) => m.exportCsv(query),
}));
vi.mock("@/lib/api/documents", () => ({
  reindexDocument: (id: string) => m.reindex(id),
  retryDocumentOcr: (id: string) => m.ocr(id),
  updateDocumentTrustStatus: (...args: unknown[]) => m.trust(...args),
}));
vi.mock("@/lib/api/collections", () => ({
  updateCollection: (...args: unknown[]) => m.collection(...args),
}));
vi.mock("@/lib/api/access-debugger", () => ({
  searchOrgUsers: () => m.people(),
}));
vi.mock("@/components/admin/portability/download", () => ({
  triggerBlobDownload: (...args: unknown[]) => m.save(...args),
}));

const ZERO = {
  total_sources: 4,
  indexed: 3,
  failed_indexing: 0,
  pending: 0,
  ocr_required: 0,
  ocr_low_confidence: 0,
  table_extraction_warnings: 0,
  missing_metadata: 0,
  stale: 0,
  deprecated: 0,
  expired: 0,
  unreviewed: 0,
  needs_review: 0,
};
const NO_CHARTS = {
  status_distribution: [],
  indexing_failures: [],
  stale_by_collection: [],
  ocr_quality_distribution: [],
  review_needs_by_owner: [],
  connector_freshness: [],
};
const ALL = [
  "assign_reviewer",
  "mark_verified",
  "mark_deprecated",
  "reindex",
  "ocr_retry",
  "view_error",
];
const row = (over: Record<string, unknown> = {}) => ({
  source_type: "file",
  source_id: "d1",
  source_name: "handbook.pdf",
  connector_name: null,
  collection_name: "HR",
  owner_id: "u1",
  owner_name: "Ada",
  status: "failed",
  last_indexed_at: null,
  last_updated_at: "2026-06-01T00:00:00Z",
  freshness: "stale",
  trust_status: "current",
  ocr_quality: "low",
  review_status: "needs_review",
  missing_metadata: true,
  available_actions: ALL,
  ...over,
});
const collection = row({
  source_type: "collection",
  source_id: "c1",
  source_name: "Policies",
  owner_id: null,
  available_actions: ["assign_reviewer", "mark_verified", "mark_deprecated"],
});
const page = (...rows: unknown[]) => ({ rows, total: rows.length });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

beforeEach(() => {
  vi.resetAllMocks();
  m.role = "admin";
  m.permissions = new Set(["documents:manage", "collections:manage"]);
  m.summary.mockResolvedValue(ZERO);
  m.charts.mockResolvedValue(NO_CHARTS);
  m.list.mockResolvedValue(page(row()));
  m.people.mockResolvedValue({
    items: [
      { user_id: "u2", email: "mia@x.org", display_name: "Mia", role: "admin" },
    ],
  });
});

describe("numbers", () => {
  it("says that nothing needs a look, all numbers on demand", async () => {
    renderWithProviders(<AdminSourceHealthPage />);
    expect(
      await screen.findByText("Nothing needs a look right now."),
    ).toBeInTheDocument();
    expect(screen.getByText("All numbers")).toBeInTheDocument();
    expect(screen.getByText("Total sources")).toBeInTheDocument();
    expect(await screen.findAllByText("No data yet.")).toHaveLength(6);
  });

  it("lists what needs a look and the details", async () => {
    m.summary.mockResolvedValue({ ...ZERO, failed_indexing: 2, stale: 1 });
    m.charts.mockResolvedValue({
      status_distribution: [
        { status: "indexed", count: 3 },
        { status: "brand_new", count: 9 },
      ],
      indexing_failures: [
        { date: "2026-06-01", failed_count: 5 },
        { date: "2026-06-02", failed_count: 0 },
      ],
      stale_by_collection: [{ collection_name: "HR docs", stale_count: 6 }],
      ocr_quality_distribution: [{ ocr_quality_status: "medium", count: 7 }],
      review_needs_by_owner: [{ owner_name: "Bo", needs_review_count: 8 }],
      connector_freshness: [
        { connector_name: "Drive", days_since_last_sync: 2 },
        { connector_name: "Jira", days_since_last_sync: null },
      ],
    });
    renderWithProviders(<AdminSourceHealthPage />);
    const list = await screen.findByRole("list", { name: "Worth a look" });
    expect(
      within(list)
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual(["Could not be processed: 2", "Outdated: 1"]);
    for (const text of ["brand new", "Fair", "HR docs", "Bo", "2 days ago"]) {
      expect(await screen.findByText(text)).toBeInTheDocument();
    }
    expect(screen.getByText("2026-06-01")).toBeInTheDocument();
    expect(screen.queryByText("2026-06-02")).toBeNull();
    expect(screen.getByText("Never")).toBeInTheDocument();
  });

  it("shows failed numbers and tries again", async () => {
    m.summary.mockRejectedValueOnce(apiError(500, "No numbers"));
    m.charts.mockRejectedValueOnce(apiError(500, "No details"));
    renderWithProviders(<AdminSourceHealthPage />);
    expect(await screen.findByText("No numbers")).toBeInTheDocument();
    press("Retry");
    expect(await screen.findByText("No details")).toBeInTheDocument();
    press("Retry");
    expect(await screen.findAllByText("No data yet.")).toHaveLength(6);
  });
});

describe("list of sources", () => {
  it("is for owners and admins", () => {
    m.role = "member";
    renderWithProviders(<AdminSourceHealthPage />);
    expect(screen.getByText("Admin access restricted")).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("shows state and problems of a source, more columns on demand", async () => {
    m.list.mockResolvedValue(
      page(
        row({ connector_name: "Drive", source_type: "connector" }),
        row({
          source_id: "d2",
          source_name: "fine.txt",
          status: "indexed",
          freshness: "fresh",
          ocr_quality: null,
          review_status: null,
          owner_name: null,
          collection_name: null,
          missing_metadata: false,
        }),
        row({ source_id: "d3", source_name: "scan.pdf", ocr_quality: "high" }),
        collection,
      ),
    );
    renderWithProviders(<AdminSourceHealthPage />);
    const link = await screen.findByRole("link", { name: "handbook.pdf" });
    expect(link).toHaveAttribute("href", "/documents/d1");
    expect(screen.getByRole("link", { name: "Policies" })).toHaveAttribute(
      "href",
      "/collections",
    );
    press("Columns");
    for (const column of [
      "Changed",
      "Collection",
      "Owner",
      "Text recognition",
      "Review",
    ]) {
      fireEvent.click(screen.getByRole("checkbox", { name: column }));
    }
    const first = within(link.closest("tr")!);
    for (const text of [
      "Drive",
      "Connector",
      "Failed",
      "Missing metadata",
      "Outdated",
      "HR",
      "Ada",
      "Hard to read",
      "Needs review",
    ]) {
      expect(first.getByText(text)).toBeInTheDocument();
    }
    const fine = within(screen.getByText("fine.txt").closest("tr")!);
    expect(fine.getByText("Ready")).toBeInTheDocument();
    expect(fine.getAllByText("-")).toHaveLength(5);
    expect(screen.getByText("Good")).toBeInTheDocument();
  });

  it("filters on the server and exports the same selection", async () => {
    m.list.mockImplementation(async (query: { page: number }) => ({
      rows: [row({ source_name: `Page ${query.page}` })],
      total: 30,
    }));
    renderWithProviders(<AdminSourceHealthPage />);
    await screen.findByText("Page 1");
    press("Next page");
    await screen.findByText("Page 2");
    type("Search by name", " hand ");
    type("Status", "failed");
    press("Filters");
    type("Metadata", "true");
    const scans = screen.getByRole("combobox", { name: "Text recognition" });
    for (const value of ["low", ""]) {
      fireEvent.change(scans, { target: { value } });
    }
    const query = {
      page: 1,
      page_size: 25,
      status: "failed",
      missing_metadata: true,
      q: "hand",
    };
    await waitFor(() => expect(m.list).toHaveBeenCalledWith(query));

    m.exportCsv.mockRejectedValueOnce(apiError(500, "No file"));
    press("Export");
    expect(await screen.findByRole("alert")).toHaveTextContent("No file");
    press("Dismiss");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    const blob = new Blob(["x"]);
    m.exportCsv.mockResolvedValue(blob);
    press("Export");
    await waitFor(() =>
      expect(m.save).toHaveBeenCalledWith(blob, "source-health.csv"),
    );
    expect(m.exportCsv).toHaveBeenLastCalledWith(query);
  });

  it("shows an error with retry, then the empty list", async () => {
    m.list.mockRejectedValueOnce(apiError(500, "Sources are down"));
    m.list.mockResolvedValueOnce(page());
    renderWithProviders(<AdminSourceHealthPage />);
    await screen.findByText("Sources are down");
    press("Retry");
    expect(await screen.findByText("No sources yet")).toBeInTheDocument();
  });
});

describe("actions of a source", () => {
  it("hides changes without the permission, the problem stays", async () => {
    m.permissions = new Set(["collections:manage"]);
    renderWithProviders(<AdminSourceHealthPage />);
    expect(
      await screen.findByRole("button", { name: "Show problem" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Actions for/ })).toBeNull();
  });

  it("offers only what the server offers", async () => {
    m.list.mockResolvedValue(page(collection));
    renderWithProviders(<AdminSourceHealthPage />);
    await openRowMenu("Policies");
    expect(screen.queryByRole("button", { name: "Process again" })).toBeNull();
    press("Mark as checked");
    await waitFor(() =>
      expect(m.collection).toHaveBeenCalledWith("c1", {
        review_status: "trusted",
      }),
    );
    await chooseRowAction("Mark as replaced");
    await waitFor(() =>
      expect(m.collection).toHaveBeenLastCalledWith("c1", {
        review_status: "archived",
      }),
    );
  });

  it("runs the jobs of a document and shows a failure", async () => {
    m.reindex.mockRejectedValueOnce(apiError(500, "Queue is down"));
    renderWithProviders(<AdminSourceHealthPage />);
    await chooseRowAction("Process again");
    expect(await screen.findByRole("alert")).toHaveTextContent("Queue is down");
    await chooseRowAction("Repeat text recognition");
    await waitFor(() => expect(m.ocr).toHaveBeenCalledWith("d1"));
    await waitFor(() => expect(m.list).toHaveBeenCalledTimes(2));
    await chooseRowAction("Mark as replaced");
    await waitFor(() =>
      expect(m.trust).toHaveBeenCalledWith("d1", {
        trust_status: "deprecated",
      }),
    );
  });

  it("chooses a reviewer from the organization", async () => {
    m.trust.mockRejectedValueOnce(apiError(500, "Not saved"));
    m.list.mockResolvedValue(page(row({ trust_status: null })));
    renderWithProviders(<AdminSourceHealthPage />);
    await chooseRowAction("Assign reviewer");
    const person = screen.getByRole("combobox", { name: /^Person/ });
    expect(person).toHaveValue("Ada");
    fireEvent.change(person, { target: { value: "mi" } });
    fireEvent.mouseDown(await screen.findByRole("option", { name: /Mia/ }));
    type(/^Review due date/, "2026-12-01");
    press("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not saved");
    press("Save");
    await closed();
    expect(m.trust).toHaveBeenLastCalledWith("d1", {
      trust_status: "current",
      review_owner_id: "u2",
      review_due_date: "2026-12-01",
    });
  });

  it("removes the reviewer of a collection", async () => {
    m.list.mockResolvedValue(
      page({ ...collection, owner_id: "u9", owner_name: null }),
    );
    renderWithProviders(<AdminSourceHealthPage />);
    await chooseRowAction("Assign reviewer");
    const person = screen.getByRole("combobox", { name: /^Person/ });
    expect(person).toHaveValue("u9");
    fireEvent.change(person, { target: { value: "" } });
    press("Save");
    await closed();
    expect(m.collection).toHaveBeenCalledWith("c1", {
      review_owner_id: null,
      review_due_date: null,
    });
  });

  it("starts without a reviewer and can be left", async () => {
    m.list.mockResolvedValue(page(collection));
    renderWithProviders(<AdminSourceHealthPage />);
    await chooseRowAction("Assign reviewer");
    expect(screen.getByRole("combobox", { name: /^Person/ })).toHaveValue("");
    press("Cancel");
    await closed();
  });

  it("explains the problem of a source", async () => {
    m.problem.mockRejectedValueOnce(apiError(500, "No details"));
    m.problem.mockResolvedValueOnce({
      error_message: "Broken PDF",
      extraction_warnings: ["Page 2 empty"],
      table_warnings: [
        { chunk_id: "a", page_number: 3, confidence: 0.456 },
        { chunk_id: "b", page_number: null, confidence: null },
      ],
    });
    renderWithProviders(<AdminSourceHealthPage />);
    await chooseRowAction("Show problem");
    const drawer = within(screen.getByRole("dialog"));
    await drawer.findByText("No details");
    fireEvent.click(drawer.getByRole("button", { name: "Retry" }));
    for (const text of [
      "Broken PDF",
      "Page 2 empty",
      "Page 3, 46% certain",
      "Page -, -% certain",
    ]) {
      expect(await drawer.findByText(text)).toBeInTheDocument();
    }
    expect(m.problem).toHaveBeenLastCalledWith("file", "d1");
    fireEvent.click(drawer.getByRole("button", { name: "Close" }));
    await closed();
  });

  it("says when no details are known", async () => {
    m.problem.mockResolvedValue({
      error_message: null,
      extraction_warnings: [],
      table_warnings: [],
    });
    renderWithProviders(<AdminSourceHealthPage />);
    await chooseRowAction("Show problem");
    expect(
      await screen.findByText("No error details recorded for this source."),
    ).toBeInTheDocument();
  });
});
