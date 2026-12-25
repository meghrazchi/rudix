import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorConnectionDetailPage } from "@/components/connectors/ConnectorConnectionDetailPage";
import type { SyncJob, SyncRun } from "@/lib/api/connector-sync";
import type { ConnectorConnectionDetail } from "@/lib/api/connectors";

const api = vi.hoisted(() => ({
  getConnectorConnection: vi.fn(),
  listSyncJobs: vi.fn(),
  listSyncRuns: vi.fn(),
  getSyncRun: vi.fn(),
}));

vi.mock("@/lib/api/connectors", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/connectors")>();
  return {
    ...actual,
    getPermissionReview: async () => ({ is_confirmed: true }),
    getConnectorConnection: (...a: unknown[]) =>
      api.getConnectorConnection(...a),
    refreshConnectorCredential: vi.fn(),
    disconnectConnector: vi.fn(),
  };
});

vi.mock("@/lib/api/connector-sync", () => ({
  listSyncConflicts: async () => ({ items: [], total: 0 }),
  listSyncJobs: (...a: unknown[]) => api.listSyncJobs(...a),
  listSyncRuns: (...a: unknown[]) => api.listSyncRuns(...a),
  getSyncRun: (...a: unknown[]) => api.getSyncRun(...a),
  retrySyncRun: vi.fn(),
  triggerSyncNow: vi.fn(),
  triggerFullResync: vi.fn(),
  updateSyncJobStatus: vi.fn(),
}));

vi.mock("@/components/connectors/ConnectorConflictPanel", () => ({
  ConnectorConflictPanel: () => null,
}));
vi.mock("@/components/connectors/ConnectorPermissionReviewPanel", () => ({
  ConnectorPermissionReviewPanel: () => null,
}));

vi.mock("next/navigation", async () =>
  (await import("@/test/navigation")).buildLiveNavigationMock(),
);

const MINUTE = 60_000;
const ago = (ms: number) => new Date(Date.now() - ms).toISOString();

function makeDetail(
  overrides: Partial<ConnectorConnectionDetail> = {},
  credentialStatus: string | null = "active",
): ConnectorConnectionDetail {
  return {
    id: "conn-1",
    provider_key: "confluence",
    provider: {
      key: "confluence",
      display_name: "Confluence",
      enabled_by_default: true,
      has_oauth: true,
      capabilities: {
        auth_type: "oauth2",
        capabilities: ["delta_sync"],
        rate_limits: [],
        export_formats: [],
        max_page_size: 100,
        notes: null,
      },
      config_schema: {
        type: "object",
        properties: {},
        required: [],
        additionalProperties: false,
      },
    },
    display_name: "Engineering Docs",
    external_account_id: "site-1",
    collection_id: null,
    status: "active",
    auth_config: {},
    last_sync_at: null,
    error_message: null,
    source_count: 0,
    indexed_document_count: 1234,
    sync_job_count: 0,
    created_at: ago(0),
    updated_at: ago(0),
    diagnostics: {
      connection_id: "conn-1",
      provider_key: "confluence",
      status: "active",
      error_message: null,
      auth_type: "oauth2",
      credential_status: credentialStatus,
      credential_version: 1,
      credential_fingerprint: "fp",
      scopes: ["read:all"],
      expires_at: null,
      metadata: {},
    },
    source_permission_snapshots: [],
    ...overrides,
  };
}

function makeJob(overrides: Partial<SyncJob> = {}): SyncJob {
  return {
    id: "job-1",
    organization_id: "org-1",
    connection_id: "conn-1",
    external_source_id: null,
    collection_id: null,
    name: "Hourly sync",
    status: "active",
    schedule: { type: "interval", interval_minutes: 30 },
    last_run_at: null,
    error_message: null,
    created_at: "2026-11-01T10:00:00Z",
    updated_at: "2026-11-01T10:00:00Z",
    ...overrides,
  };
}

function makeRun(overrides: Partial<SyncRun> = {}): SyncRun {
  return {
    id: "run-1",
    organization_id: "org-1",
    sync_job_id: "job-1",
    connection_id: "conn-1",
    external_source_id: null,
    status: "completed",
    trigger_type: "manual",
    sync_version: 1,
    started_at: "2026-11-01T10:00:00Z",
    completed_at: "2026-11-01T10:00:30Z",
    items_seen: 3,
    items_upserted: 2,
    items_deleted: 1,
    cursor_before: {},
    cursor_after: {},
    error_message: null,
    error_details: {},
    created_at: "2026-11-01T10:00:00Z",
    updated_at: "2026-11-01T10:00:00Z",
    ...overrides,
  };
}

function setData(jobs: SyncJob[], runs: SyncRun[]) {
  api.listSyncJobs.mockResolvedValue({ items: jobs, total: jobs.length });
  api.listSyncRuns.mockResolvedValue({ items: runs, total: runs.length });
  api.getSyncRun.mockResolvedValue(runs[0] ?? makeRun());
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ConnectorConnectionDetailPage connectionId="conn-1" />
    </QueryClientProvider>,
  );
}

function statValue(label: string): string {
  return screen.getByText(label).nextElementSibling?.textContent ?? "";
}

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, "", "/connectors/conn-1");
  api.getConnectorConnection.mockResolvedValue(makeDetail());
  setData([], []);
});

describe("ConnectorConnectionDetailPage load states", () => {
  it("shows the loading state", () => {
    api.getConnectorConnection.mockReturnValue(new Promise(() => {}));
    renderPage();
    expect(screen.getByText("Loading connector details…")).toBeInTheDocument();
  });

  it("shows the error state with a back link and retries", async () => {
    api.getConnectorConnection.mockRejectedValueOnce(new Error("gone"));
    renderPage();

    expect(await screen.findByText("gone")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /back to connectors/i }),
    ).toHaveAttribute("href", "/admin/sources/connectors");

    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText("Engineering Docs")).toBeInTheDocument();
    expect(api.getConnectorConnection).toHaveBeenCalledTimes(2);
  });

  it("shows the runs loading state, then the empty state", async () => {
    let resolveRuns: (value: unknown) => void = () => {};
    api.listSyncRuns.mockReturnValue(
      new Promise((resolve) => {
        resolveRuns = resolve;
      }),
    );
    renderPage();

    await screen.findByText("Engineering Docs");
    expect(screen.queryByText("No syncs yet")).not.toBeInTheDocument();
    resolveRuns({ items: [], total: 0 });
    expect(await screen.findByText("No syncs yet")).toBeInTheDocument();
    expect(screen.queryByText("Sync log")).not.toBeInTheDocument();
    expect(statValue("Schedule")).toBe("None");
    expect(statValue("Next sync")).toBe("Not scheduled");
    expect(statValue("Last sync")).toBe("Never");
    expect(statValue("Sync status")).toBe("No schedule");
    expect(statValue("Documents")).toBe((1234).toLocaleString());
  });
});

describe("ConnectorConnectionDetailPage runs", () => {
  it("offers a retry when the runs fail to load", async () => {
    api.listSyncRuns.mockRejectedValueOnce(new Error("runs offline"));
    renderPage();
    expect(await screen.findByText("runs offline")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText("No syncs yet")).toBeInTheDocument();
  });
});

describe("ConnectorConnectionDetailPage sync status", () => {
  const cases: Array<{
    name: string;
    connection?: Partial<ConnectorConnectionDetail>;
    credential?: string;
    jobs?: SyncJob[];
    runs?: SyncRun[];
    expected: string;
  }> = [
    {
      name: "a running run",
      runs: [makeRun({ status: "running", completed_at: null })],
      expected: "Running",
    },
    {
      name: "a queued run",
      runs: [makeRun({ status: "queued", completed_at: null })],
      expected: "Queued",
    },
    {
      name: "a revoked connection",
      connection: { status: "revoked" },
      expected: "Disconnected",
    },
    {
      name: "a disabled connection",
      connection: { status: "disabled" },
      expected: "Disconnected",
    },
    {
      name: "a connection with an error",
      connection: { status: "error" },
      expected: "Needs attention",
    },
    {
      name: "an expired credential",
      credential: "expired",
      expected: "Needs attention",
    },
    {
      name: "a failed latest run",
      jobs: [makeJob()],
      runs: [makeRun({ status: "failed" })],
      expected: "Last sync failed",
    },
    {
      name: "a paused job",
      jobs: [makeJob({ status: "paused" })],
      expected: "Paused",
    },
    { name: "an active job", jobs: [makeJob()], expected: "Healthy" },
  ];

  it.each(cases)(
    "reports $expected for $name",
    async ({ connection, credential, jobs, runs, expected }) => {
      api.getConnectorConnection.mockResolvedValue(
        makeDetail(connection, credential ?? "active"),
      );
      setData(jobs ?? [], runs ?? []);
      renderPage();

      await screen.findByText("Engineering Docs");
      await waitFor(() => expect(statValue("Sync status")).toBe(expected));
    },
  );
});

describe("ConnectorConnectionDetailPage time labels", () => {
  it.each([
    [10_000, "10 seconds ago"],
    [5 * MINUTE, "5 minutes ago"],
    [3 * 60 * MINUTE, "3 hours ago"],
    [2 * 24 * 60 * MINUTE, "2 days ago"],
  ])("formats a last sync %i ms ago as %s", async (offset, expected) => {
    api.getConnectorConnection.mockResolvedValue(
      makeDetail({ last_sync_at: ago(offset) }),
    );
    renderPage();
    await screen.findByText("Engineering Docs");
    expect(statValue("Last sync")).toBe(expected);
  });

  it("falls back to the last completed run for the last sync", async () => {
    setData([], [makeRun({ completed_at: ago(5 * MINUTE) })]);
    renderPage();
    await screen.findByText("Engineering Docs");
    await waitFor(() => expect(statValue("Last sync")).toBe("5 minutes ago"));
  });

  it("schedules the next sync one default interval after the last one", async () => {
    setData(
      [
        makeJob({
          schedule: { type: "interval" },
          last_run_at: ago(20 * MINUTE + 5000),
        }),
      ],
      [],
    );
    renderPage();
    expect(await screen.findByText("Every 60 min")).toBeInTheDocument();
    expect(statValue("Next sync")).toBe("in 40 minutes");
  });

  it("calls an overdue sync due now, counted from the creation", async () => {
    setData([makeJob()], []);
    renderPage();
    await screen.findByText("Every 30 min");
    expect(statValue("Next sync")).toBe("Due now");
  });

  it("shows manual-only schedules without a next date", async () => {
    setData([makeJob({ schedule: { type: "manual_only" } })], []);
    renderPage();
    await screen.findByText("Hourly sync");
    expect(statValue("Next sync")).toBe("Not scheduled");
    expect(statValue("Schedule")).toBe("Manual onlyHourly sync");
  });
});

describe("ConnectorConnectionDetailPage panels", () => {
  it("flags an errored connection as needing attention", async () => {
    api.getConnectorConnection.mockResolvedValue(
      makeDetail({ status: "error", error_message: "Token rejected" }),
    );
    renderPage();
    await screen.findByText("Engineering Docs");
    expect(screen.getByText("Token rejected")).toBeInTheDocument();
    expect(statValue("Sync status")).toBe("Needs attention");
  });

  it("shows an unknown credential status as received", async () => {
    window.history.replaceState(null, "", "/connectors/conn-1?tab=access");
    api.getConnectorConnection.mockResolvedValue(
      makeDetail({}, "weird_status"),
    );
    renderPage();
    expect(await screen.findByText("weird_status")).toBeInTheDocument();
  });

  it("handles missing diagnostics and account id", async () => {
    window.history.replaceState(null, "", "/connectors/conn-1?tab=access");
    api.getConnectorConnection.mockResolvedValue(
      makeDetail({
        external_account_id: null,
        diagnostics: undefined as never,
      }),
    );
    renderPage();
    await screen.findByText("Engineering Docs");
    expect(screen.getByText("Unknown")).toBeInTheDocument();
    expect(screen.getByText("No scopes cached.")).toBeInTheDocument();
    expect(screen.getByText("Confluence")).toBeInTheDocument();
    expect(screen.queryByText("Expires")).toBeNull();
  });

  it("shows the state and expiry of the credential", async () => {
    window.history.replaceState(null, "", "/connectors/conn-1?tab=access");
    const detail = makeDetail();
    detail.diagnostics.expires_at = ago(-2 * 24 * 60 * MINUTE - 5000);
    api.getConnectorConnection.mockResolvedValue(detail);
    renderPage();
    await screen.findByText("Engineering Docs");
    expect(statValue("Status")).toBe("Active");
    expect(statValue("Expires")).toBe("in 2 days");
  });

  it("names a disabled schedule and offers to resume it", async () => {
    setData([makeJob({ status: "disabled" })], []);
    renderPage();
    await screen.findByText("Every 30 min");
    expect(statValue("Schedule")).toBe("Every 30 minHourly sync, Disabled");
    await userEvent.click(screen.getByRole("button", { name: "More actions" }));
    expect(
      screen.getByRole("button", { name: "Resume schedule" }),
    ).toBeEnabled();
  });

  it("renders durations, unknown statuses and recent errors in the table", async () => {
    setData(
      [],
      [
        makeRun({
          id: "a",
          status: "failed",
          started_at: null,
          completed_at: null,
          error_message: "Quota exceeded",
        }),
        makeRun({ id: "b", completed_at: "2026-11-01T10:02:05Z" }),
        makeRun({ id: "c", status: "weird" as SyncRun["status"] }),
      ],
    );
    renderPage();

    expect(await screen.findByText("2m 5s")).toBeInTheDocument();
    expect(screen.getByText("30s")).toBeInTheDocument();
    expect(screen.getByText("weird")).toBeInTheDocument();
    expect(screen.getByText("Quota exceeded")).toBeInTheDocument();
    // duration and start of the run that never started
    expect(screen.getAllByText("-")).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1);
  });

  it("shows indeterminate progress for a queued run without items", async () => {
    setData(
      [makeJob()],
      [
        makeRun({
          status: "queued",
          trigger_type: "scheduled",
          started_at: null,
          completed_at: null,
          items_seen: 0,
          items_upserted: 0,
        }),
      ],
    );
    renderPage();

    expect(
      await screen.findByText("Scheduled sync in progress"),
    ).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).not.toHaveAttribute(
      "aria-valuenow",
    );
    expect(screen.getByRole("button", { name: /syncing/i })).toBeDisabled();
  });

  it("caps progress below 100 percent while a run is active", async () => {
    setData(
      [makeJob()],
      [
        makeRun({
          status: "running",
          completed_at: null,
          items_seen: 10,
          items_upserted: 10,
        }),
      ],
    );
    renderPage();
    expect(await screen.findByRole("progressbar")).toHaveAttribute(
      "aria-valuenow",
      "99",
    );
    expect(screen.getByText("10 of 10 items")).toBeInTheDocument();
  });
});
