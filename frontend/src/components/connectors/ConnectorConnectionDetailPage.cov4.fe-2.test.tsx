import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorConnectionDetailPage } from "@/components/connectors/ConnectorConnectionDetailPage";
import type { SyncJob, SyncRun } from "@/lib/api/connector-sync";
import type { ConnectorConnectionDetail } from "@/lib/api/connectors";
import { queryKeys } from "@/lib/api/query";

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

const detail = {
  id: "conn-1",
  provider_key: "confluence",
  provider: {
    key: "confluence",
    display_name: "Confluence",
    capabilities: { auth_type: "oauth2" },
  },
  display_name: "Engineering Docs",
  external_account_id: null,
  status: "active",
  last_sync_at: null,
  error_message: null,
  indexed_document_count: 0,
  diagnostics: null,
} as unknown as ConnectorConnectionDetail;

function makeRun(overrides: Partial<SyncRun> = {}): SyncRun {
  return {
    id: "run-1",
    organization_id: "org-1",
    sync_job_id: "job-1",
    connection_id: "conn-1",
    external_source_id: null,
    status: "running",
    trigger_type: "manual",
    sync_version: 1,
    started_at: "2026-11-01T10:00:00Z",
    completed_at: null,
    items_seen: 0,
    items_upserted: 0,
    items_deleted: 0,
    cursor_before: {},
    cursor_after: {},
    error_message: null,
    error_details: {},
    created_at: "2026-11-01T10:00:00Z",
    updated_at: "2026-11-01T10:00:00Z",
    ...overrides,
  };
}

let currentRun: SyncRun = makeRun();

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ConnectorConnectionDetailPage connectionId="conn-1" />
    </QueryClientProvider>,
  );
  return client;
}

async function pushRun(client: QueryClient, overrides: Partial<SyncRun>) {
  currentRun = { ...currentRun, ...overrides };
  await act(async () => {
    client.setQueryData(queryKeys.connectorSyncRun("run-1"), currentRun);
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

function useRun(run: SyncRun) {
  currentRun = run;
  api.listSyncRuns.mockResolvedValue({ items: [run], total: 1 });
  api.getSyncRun.mockImplementation(async () => currentRun);
}

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, "", "/connectors/conn-1");
  api.getConnectorConnection.mockResolvedValue(detail);
  api.listSyncJobs.mockResolvedValue({ items: [], total: 0 });
  useRun(makeRun());
});

describe("ConnectorConnectionDetailPage live log updates", () => {
  it("only logs changes that matter, including while another tab is open", async () => {
    // a negative item count is malformed; the next delta is counted from zero
    useRun(makeRun({ status: "queued", items_seen: -1 }));
    const client = renderPage();
    expect(
      await screen.findByText(/Manual sync started \(v1\)/),
    ).toBeInTheDocument();

    await pushRun(client, { items_seen: 5, items_upserted: 2 });
    expect(
      screen.getByText(/5 more items read, 2 saved so far/),
    ).toBeInTheDocument();

    // queued -> running is not a terminal state, so nothing is logged
    await pushRun(client, { status: "running" });
    // neither is a change to the indexed count alone
    await pushRun(client, { items_upserted: 3 });
    expect(screen.getAllByText("INFO")).toHaveLength(2);

    await userEvent.click(screen.getByRole("tab", { name: "Conflicts" }));
    await pushRun(client, { status: "cancelled" });
    expect(screen.queryByText(/Sync was cancelled/)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: "Sync" }));
    expect(screen.getByText(/Sync was cancelled/)).toBeInTheDocument();
    expect(screen.getAllByText("INFO")).toHaveLength(2);
    expect(screen.getAllByText("WARN")).toHaveLength(1);
  });
});

describe("ConnectorConnectionDetailPage schedule", () => {
  it("shows an untranslated job status as received", async () => {
    const job = {
      id: "job-1",
      connection_id: "conn-1",
      name: "Hourly sync",
      status: "archived",
      schedule: { type: "manual_only" },
      last_run_at: null,
      created_at: "2026-11-01T10:00:00Z",
    } as unknown as SyncJob;
    api.listSyncJobs.mockResolvedValue({ items: [job], total: 1 });
    api.listSyncRuns.mockResolvedValue({ items: [], total: 0 });
    renderPage();

    expect(
      (await screen.findByText("Hourly sync", { selector: "bdi" }))
        .parentElement,
    ).toHaveTextContent("Hourly sync, archived");
  });
});
