import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorConnectionDetailPage } from "@/components/connectors/ConnectorConnectionDetailPage";
import type { SyncJob, SyncRun } from "@/lib/api/connector-sync";
import { queryKeys } from "@/lib/api/query";

const api = vi.hoisted(() => ({
  getConnectorConnection: vi.fn(),
  refreshConnectorCredential: vi.fn(),
  disconnectConnector: vi.fn(),
  listSyncJobs: vi.fn(),
  listSyncRuns: vi.fn(),
  getSyncRun: vi.fn(),
  retrySyncRun: vi.fn(),
  triggerSyncNow: vi.fn(),
  triggerFullResync: vi.fn(),
  updateSyncJobStatus: vi.fn(),
}));

vi.mock("@/lib/api/connectors", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/connectors")>();
  return {
    ...actual,
    getPermissionReview: async () => ({ is_confirmed: true }),
    getConnectorConnection: (...a: unknown[]) =>
      api.getConnectorConnection(...a),
    refreshConnectorCredential: (...a: unknown[]) =>
      api.refreshConnectorCredential(...a),
    disconnectConnector: (...a: unknown[]) => api.disconnectConnector(...a),
  };
});

vi.mock("@/lib/api/connector-sync", () => ({
  listSyncConflicts: async () => ({ items: [], total: 0 }),
  listSyncJobs: (...a: unknown[]) => api.listSyncJobs(...a),
  listSyncRuns: (...a: unknown[]) => api.listSyncRuns(...a),
  getSyncRun: (...a: unknown[]) => api.getSyncRun(...a),
  retrySyncRun: (...a: unknown[]) => api.retrySyncRun(...a),
  triggerSyncNow: (...a: unknown[]) => api.triggerSyncNow(...a),
  triggerFullResync: (...a: unknown[]) => api.triggerFullResync(...a),
  updateSyncJobStatus: (...a: unknown[]) => api.updateSyncJobStatus(...a),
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
  diagnostics: { credential_status: null, scopes: [], expires_at: null },
};

const job: SyncJob = {
  id: "job-1",
  organization_id: "org-1",
  connection_id: "conn-1",
  external_source_id: null,
  collection_id: null,
  name: "Hourly sync",
  status: "active",
  schedule: { type: "interval", interval_minutes: 60 },
  last_run_at: null,
  error_message: null,
  created_at: "2026-11-01T10:00:00Z",
  updated_at: "2026-11-01T10:00:00Z",
};

function makeRun(overrides: Partial<SyncRun> = {}): SyncRun {
  return {
    id: "run-1",
    organization_id: "org-1",
    sync_job_id: "job-1",
    connection_id: "conn-1",
    external_source_id: null,
    status: "running",
    trigger_type: "manual",
    sync_version: 7,
    started_at: "2026-11-01T10:00:00Z",
    completed_at: null,
    items_seen: 12,
    items_upserted: 4,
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

function setRuns(runs: SyncRun[]) {
  api.listSyncRuns.mockResolvedValue({ items: runs, total: runs.length });
  if (runs[0]) api.getSyncRun.mockResolvedValue(runs[0]);
}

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

/** Renders with one running run and waits for the run detail poll to settle. */
async function renderLive() {
  setRuns([makeRun()]);
  const client = renderPage();
  await waitFor(() =>
    expect(
      client.getQueryData(queryKeys.connectorSyncRun("run-1")),
    ).toBeDefined(),
  );
  await screen.findByText("Manual sync started (v7)");
  return client;
}

function pushRunDetail(client: QueryClient, run: SyncRun) {
  api.getSyncRun.mockResolvedValue(run);
  client.setQueryData(queryKeys.connectorSyncRun(run.id), run);
}

/** Opens the menu, chooses an entry and confirms it when it asks first. */
async function choose(name: RegExp) {
  await openMenu();
  await userEvent.click(screen.getByRole("button", { name }));
  const dialog = screen.queryByRole("dialog");
  if (dialog) {
    await userEvent.click(within(dialog).getByRole("button", { name }));
  }
}

async function openMenu() {
  await userEvent.click(
    await screen.findByRole("button", { name: "More actions" }),
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, "", "/connectors/conn-1");
  api.getConnectorConnection.mockResolvedValue(detail);
  api.listSyncJobs.mockResolvedValue({ items: [job], total: 1 });
  api.getSyncRun.mockResolvedValue(makeRun());
  api.refreshConnectorCredential.mockResolvedValue({});
  api.disconnectConnector.mockResolvedValue({});
  api.retrySyncRun.mockResolvedValue({});
  api.triggerSyncNow.mockResolvedValue({});
  api.triggerFullResync.mockResolvedValue({});
  api.updateSyncJobStatus.mockResolvedValue(job);
  setRuns([]);
});

describe("ConnectorConnectionDetailPage live log", () => {
  it("logs the start, discovery and scan progress of a run", async () => {
    const client = await renderLive();
    expect(
      screen.getByText("12 items discovered, indexing…"),
    ).toBeInTheDocument();
    expect(screen.getByText("Processing…")).toBeInTheDocument();

    pushRunDetail(client, makeRun({ items_seen: 20, items_upserted: 10 }));
    expect(
      await screen.findByText("8 more items read, 10 saved so far"),
    ).toBeInTheDocument();

    pushRunDetail(client, makeRun({ items_seen: 5, items_upserted: 11 }));
    expect(
      await screen.findByText("5 items read, 11 saved"),
    ).toBeInTheDocument();
  });

  it("logs completion from the run detail poll", async () => {
    const client = await renderLive();
    pushRunDetail(
      client,
      makeRun({
        status: "completed",
        completed_at: "2026-11-01T10:05:00Z",
        items_upserted: 12,
        items_deleted: 1,
      }),
    );
    expect(
      await screen.findByText("Sync complete: 12 saved, 1 deleted."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Processing…")).not.toBeInTheDocument();
  });

  it("logs the failure message and up to five scalar error details", async () => {
    const client = await renderLive();
    pushRunDetail(
      client,
      makeRun({
        status: "failed",
        error_message: "Provider exploded",
        error_details: {
          nested: { secret: true },
          code: "auth_error",
          retries: 3,
          a: "1",
          b: "2",
          c: "3",
          sixth: "dropped",
        },
      }),
    );
    expect(
      (await screen.findAllByText("Provider exploded")).length,
    ).toBeGreaterThan(0);
    expect(screen.getByText("code: auth_error")).toBeInTheDocument();
    expect(screen.getByText("retries: 3")).toBeInTheDocument();
    expect(screen.queryByText(/nested:/)).not.toBeInTheDocument();
    expect(screen.queryByText("sixth: dropped")).not.toBeInTheDocument();
    expect(screen.getAllByText("ERROR")[0]).toHaveClass("text-app-danger");
  });

  it("logs a generic message for a failure without detail", async () => {
    const client = await renderLive();
    pushRunDetail(
      client,
      makeRun({ status: "failed", error_details: undefined as never }),
    );
    expect(
      await screen.findByText("Sync failed with an unknown error."),
    ).toBeInTheDocument();
  });

  it("warns when the run is cancelled", async () => {
    const client = await renderLive();
    pushRunDetail(client, makeRun({ status: "cancelled" }));
    expect(await screen.findByText("Sync was cancelled.")).toBeInTheDocument();
    expect(screen.getByText("WARN")).toHaveClass("text-app-warning");
  });

  it("logs completion when the run list reports it before the run detail poll", async () => {
    const client = await renderLive();
    const done = makeRun({
      status: "completed",
      completed_at: "2026-11-01T10:05:00Z",
    });
    setRuns([done]);
    client.setQueryData(queryKeys.connectorSyncRuns("conn-1"), {
      items: [done],
      total: 1,
    });
    expect(
      await screen.findByText("Sync complete: 4 saved, 0 deleted."),
    ).toBeInTheDocument();
  });

  it("reloads the connection once the active run finishes", async () => {
    const client = await renderLive();
    expect(api.getConnectorConnection).toHaveBeenCalledTimes(1);
    client.setQueryData(queryKeys.connectorSyncRuns("conn-1"), {
      items: [makeRun({ status: "completed" })],
      total: 1,
    });
    await waitFor(() =>
      expect(api.getConnectorConnection).toHaveBeenCalledTimes(2),
    );
  });

  it("downloads the log as text", async () => {
    let blob: Blob | null = null;
    const createObjectURL = vi.fn((value: Blob) => {
      blob = value;
      return "blob:log";
    });
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});

    await renderLive();
    await userEvent.click(screen.getByRole("button", { name: "Download log" }));
    expect(click).toHaveBeenCalledTimes(1);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:log");
    const text = await new Promise<string>((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.readAsText(blob as unknown as Blob);
    });
    expect(text).toContain("INFO: Manual sync started (v7)");
    expect(text).toContain("\n");
    click.mockRestore();
  });
});

describe("ConnectorConnectionDetailPage actions", () => {
  it("starts a sync for the active job and shows the pending label", async () => {
    let resolve: (value: unknown) => void = () => {};
    api.triggerSyncNow.mockReturnValue(
      new Promise((r) => {
        resolve = r;
      }),
    );
    renderPage();
    await screen.findByRole("switch", { name: "Every hour" });
    await userEvent.click(screen.getByRole("button", { name: /sync now/i }));

    expect(
      await screen.findByRole("button", { name: /starting…/i }),
    ).toBeDisabled();
    expect(api.triggerSyncNow).toHaveBeenCalledWith("conn-1", "job-1");
    resolve({});
    await waitFor(() => expect(api.listSyncRuns).toHaveBeenCalledTimes(2));
  });

  it("shows the error when a sync cannot be started", async () => {
    api.triggerSyncNow.mockRejectedValue(new Error("sync refused"));
    renderPage();
    await screen.findByRole("switch", { name: "Every hour" });
    await userEvent.click(screen.getByRole("button", { name: /sync now/i }));
    expect(await screen.findByText("sync refused")).toBeInTheDocument();
  });

  it("pauses an active schedule and reloads the jobs", async () => {
    renderPage();
    await screen.findByRole("switch", { name: "Every hour" });
    await userEvent.click(screen.getByRole("switch", { name: "Every hour" }));
    await waitFor(() =>
      expect(api.updateSyncJobStatus).toHaveBeenCalledWith(
        "conn-1",
        "job-1",
        "paused",
      ),
    );
    await waitFor(() => expect(api.listSyncJobs).toHaveBeenCalledTimes(2));
  });

  it("resumes a paused schedule and reports a failure", async () => {
    api.listSyncJobs.mockResolvedValue({
      items: [{ ...job, status: "paused" }],
      total: 1,
    });
    api.updateSyncJobStatus.mockRejectedValue(new Error("resume failed"));
    renderPage();
    await screen.findByRole("switch", { name: "Every hour" });
    await userEvent.click(screen.getByRole("switch", { name: "Every hour" }));
    expect(api.updateSyncJobStatus).toHaveBeenCalledWith(
      "conn-1",
      "job-1",
      "active",
    );
    expect(await screen.findByText("resume failed")).toBeInTheDocument();
  });

  it("reconnects the credential and reloads the connection", async () => {
    renderPage();
    await openMenu();
    await userEvent.click(screen.getByRole("button", { name: /reconnect/i }));

    expect(api.refreshConnectorCredential).toHaveBeenCalledWith("conn-1");
    await waitFor(() =>
      expect(api.getConnectorConnection).toHaveBeenCalledTimes(2),
    );
    expect(
      screen.queryByRole("button", { name: /reconnect/i }),
    ).not.toBeInTheDocument();
  });

  it("opens the page for a new key when the source uses one", async () => {
    const connection = await api.getConnectorConnection();
    api.getConnectorConnection.mockResolvedValue({
      ...connection,
      provider_key: "amazon_s3",
      provider: {
        ...connection.provider,
        capabilities: {
          ...connection.provider.capabilities,
          auth_type: "service_account",
        },
      },
    });
    renderPage();
    await openMenu();
    expect(screen.getByRole("link", { name: /reconnect/i })).toHaveAttribute(
      "href",
      "/connectors/new/amazon_s3?connection=conn-1",
    );
  });

  it("queues a full resync", async () => {
    renderPage();
    await screen.findByRole("switch", { name: "Every hour" });
    await choose(/read everything again/i);
    await waitFor(() =>
      expect(api.triggerFullResync).toHaveBeenCalledWith("conn-1", "job-1"),
    );
    await waitFor(() => expect(api.listSyncRuns).toHaveBeenCalledTimes(2));
  });

  it.each([
    [/reconnect/i, "refreshConnectorCredential", "Reconnecting…"],
    [/read everything again/i, "triggerFullResync", "Queuing…"],
    [/disconnect/i, "disconnectConnector", "Disconnecting…"],
  ] as const)(
    "disables %s while it is pending",
    async (name, method, pendingLabel) => {
      api[method].mockReturnValue(new Promise(() => {}));
      renderPage();
      await choose(name);
      await openMenu();
      expect(
        screen.getByRole("button", { name: new RegExp(pendingLabel) }),
      ).toBeDisabled();
    },
  );

  it.each([
    [/reconnect/i, "refreshConnectorCredential"],
    [/read everything again/i, "triggerFullResync"],
    [/disconnect/i, "disconnectConnector"],
  ] as const)("shows the error when %s fails", async (name, method) => {
    api[method].mockRejectedValue(new Error(`${method} failed`));
    renderPage();
    await choose(name);
    expect(await screen.findByText(`${method} failed`)).toBeInTheDocument();
    expect(window.location.pathname).toBe("/connectors/conn-1");
  });

  it("closes the menu on an outside click only", async () => {
    renderPage();
    await openMenu();
    fireEvent.pointerDown(screen.getByRole("button", { name: /reconnect/i }));
    expect(
      screen.getByRole("button", { name: /reconnect/i }),
    ).toBeInTheDocument();
    fireEvent.pointerDown(document.body);
    expect(
      screen.queryByRole("button", { name: /reconnect/i }),
    ).not.toBeInTheDocument();
  });

  it("does nothing when a far-reaching action is not confirmed", async () => {
    renderPage();
    await openMenu();
    await userEvent.click(screen.getByRole("button", { name: "Disconnect" }));
    expect(
      screen.getByRole("dialog", { name: "Disconnect Engineering Docs?" }),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.disconnectConnector).not.toHaveBeenCalled();
  });

  it("retries a failed run and reloads runs and connection", async () => {
    setRuns([makeRun({ status: "failed" })]);
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(api.retrySyncRun).toHaveBeenCalledWith("run-1");
    await waitFor(() => {
      expect(api.listSyncRuns).toHaveBeenCalledTimes(2);
      expect(api.getConnectorConnection).toHaveBeenCalledTimes(2);
    });
  });

  it("shows the error when a retry fails", async () => {
    setRuns([makeRun({ status: "failed" })]);
    api.retrySyncRun.mockRejectedValue(new Error("retry refused"));
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("retry refused")).toBeInTheDocument();
  });
});
