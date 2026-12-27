import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorConnectionDetailPage } from "@/components/connectors/ConnectorConnectionDetailPage";
import type { SyncJob, SyncRun } from "@/lib/api/connector-sync";
import { ApiClientError } from "@/lib/api/errors";

const api = vi.hoisted(() => ({
  getConnectorConnection: vi.fn(),
  getPermissionReview: vi.fn(),
  listSyncJobs: vi.fn(),
  listSyncRuns: vi.fn(),
  getSyncRun: vi.fn(),
  createSyncJob: vi.fn(),
  updateSyncJobStatus: vi.fn(),
  cancelSyncRun: vi.fn(),
  triggerSyncNow: vi.fn(),
}));

vi.mock("@/lib/api/connectors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/connectors")>()),
  getConnectorConnection: api.getConnectorConnection,
  getPermissionReview: api.getPermissionReview,
}));
vi.mock("@/lib/api/connector-sync", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/connector-sync")>()),
  listSyncJobs: api.listSyncJobs,
  listSyncRuns: api.listSyncRuns,
  getSyncRun: api.getSyncRun,
  createSyncJob: api.createSyncJob,
  updateSyncJobStatus: api.updateSyncJobStatus,
  cancelSyncRun: api.cancelSyncRun,
  triggerSyncNow: api.triggerSyncNow,
  listSyncConflicts: async () => ({ items: [], total: 0 }),
}));
vi.mock("next/navigation", async () =>
  (await import("@/test/navigation")).buildLiveNavigationMock(),
);

const MINUTE = 60_000;
const ago = (ms: number) => new Date(Date.now() - ms).toISOString();

const connection = {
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

function makeJob(overrides: Partial<SyncJob> = {}): SyncJob {
  return {
    id: "job-1",
    organization_id: "org-1",
    connection_id: "conn-1",
    external_source_id: null,
    collection_id: null,
    name: "Team wiki",
    status: "active",
    schedule: { type: "interval", interval_minutes: 60 },
    last_run_at: ago(10 * MINUTE),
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
    status: "running",
    trigger_type: "scheduled",
    sync_version: 1,
    started_at: ago(MINUTE),
    completed_at: null,
    items_seen: 0,
    items_upserted: 0,
    items_deleted: 0,
    cursor_before: {},
    cursor_after: {},
    error_message: null,
    error_details: {},
    created_at: ago(MINUTE),
    updated_at: ago(MINUTE),
    ...overrides,
  };
}

const setJobs = (...items: SyncJob[]) =>
  api.listSyncJobs.mockResolvedValue({ items, total: items.length });

function setRuns(...items: SyncRun[]) {
  api.listSyncRuns.mockResolvedValue({ items, total: items.length });
  api.getSyncRun.mockResolvedValue(items[0]);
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
}

const click = async (role: string, name: string | RegExp) =>
  userEvent.click(await screen.findByRole(role, { name }));

const schedules = async () =>
  within(await screen.findByRole("region", { name: "Schedule" }));

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, "", "/connectors/conn-1");
  api.getConnectorConnection.mockResolvedValue(connection);
  api.getPermissionReview.mockResolvedValue({ is_confirmed: true });
  api.createSyncJob.mockResolvedValue(makeJob({ id: "job-new" }));
  api.updateSyncJobStatus.mockResolvedValue(makeJob());
  api.cancelSyncRun.mockResolvedValue(makeRun({ status: "cancelled" }));
  api.triggerSyncNow.mockResolvedValue({});
  setJobs(makeJob());
  setRuns();
});

describe("schedules of a connection", () => {
  it("lists the schedules with interval, name, next sync and time zone", async () => {
    setJobs(
      makeJob(),
      makeJob({
        id: "job-2",
        name: "Every 2 days",
        last_run_at: null,
        schedule: { type: "interval", interval_minutes: 2880 },
        error_message: "Provider is not reachable",
      }),
      makeJob({
        id: "job-3",
        status: "paused",
        schedule: { type: "interval", interval_minutes: 99_999 },
      }),
      makeJob({ id: "job-4", schedule: { type: "manual_only" } }),
    );
    renderPage();
    const section = await schedules();
    expect(
      await section.findByRole("switch", { name: "Every hour" }),
    ).toHaveAccessibleDescription(/^Next sync .+20\d\d.+, Team wiki$/);
    expect(
      section.getByRole("switch", { name: "Every 2 days" }),
    ).toHaveAccessibleDescription("Due now");
    const paused = section.getByRole("switch", { name: "Every week" });
    expect(paused).not.toBeChecked();
    expect(paused).toHaveAccessibleDescription("Off, Team wiki");
    expect(
      section.getByRole("switch", { name: "Manual only" }),
    ).toHaveAccessibleDescription("Team wiki");
    expect(section.getByText("Provider is not reachable")).toBeInTheDocument();
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    expect(
      section.getByText(`Times are shown in your time zone (${zone}).`),
    ).toBeInTheDocument();
    // The header counts the other active ones and shows the first planned sync.
    expect(screen.getByText("and 2 more")).toBeInTheDocument();
    expect(screen.getAllByText("Due now")).not.toHaveLength(0);
  });

  it("shows a name that repeats the interval only once", async () => {
    setJobs(makeJob({ name: "Every hour", status: "paused" }));
    renderPage();
    expect(
      await screen.findByRole("switch", { name: "Every hour" }),
    ).toHaveAccessibleDescription("Off");
    expect(
      screen.getByText("Schedule", { selector: "dt" }).nextElementSibling,
    ).toHaveTextContent(/^Every hourPaused$/);
  });

  it("counts the next sync from the last scheduled start", async () => {
    setRuns(
      makeRun({ status: "completed", created_at: ago(20 * MINUTE + 5000) }),
    );
    renderPage();
    expect(await screen.findByText("in 40 minutes")).toBeInTheDocument();
  });

  it("has loading, error and empty states of its own", async () => {
    api.listSyncJobs.mockRejectedValueOnce(new Error("jobs offline"));
    renderPage();
    const section = await schedules();
    expect(await section.findByText("jobs offline")).toBeInTheDocument();
    setJobs();
    await userEvent.click(section.getByRole("button", { name: /retry/i }));
    expect(await section.findByText("No schedule")).toBeInTheDocument();
  });

  it("shows a forbidden state to someone the server refuses", async () => {
    api.listSyncJobs.mockRejectedValue(
      new ApiClientError({
        status: 403,
        code: "forbidden",
        message: "Insufficient role",
        details: null,
        requestId: null,
        userMessage: "Insufficient role",
        actionMessage: null,
        retryable: false,
      }),
    );
    renderPage();
    const section = await schedules();
    expect(
      await section.findByRole("heading", {
        level: 2,
        name: "You do not have access",
      }),
    ).toBeInTheDocument();
    expect(section.queryByRole("button", { name: /retry/i })).toBeNull();
  });

  it("adds a schedule named after its interval", async () => {
    setJobs();
    renderPage();
    await click("button", "Add schedule");
    const dialog = within(
      await screen.findByRole("dialog", { name: "Add a schedule" }),
    );
    await userEvent.selectOptions(
      dialog.getByLabelText("How often"),
      "Every 6 hours",
    );
    await userEvent.click(dialog.getByRole("button", { name: "Add schedule" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.createSyncJob).toHaveBeenCalledWith("conn-1", {
      name: "Every 6 hours",
      schedule: { type: "interval", interval_minutes: 360 },
      external_source_id: null,
      collection_id: null,
    });
    expect(api.updateSyncJobStatus).not.toHaveBeenCalled();
    expect(api.listSyncJobs).toHaveBeenCalledTimes(2);
  });

  it("keeps the dialog open with the error, and cancel clears it", async () => {
    api.createSyncJob.mockRejectedValue(new Error("too many requests"));
    renderPage();
    await click("button", "Add schedule");
    const dialog = within(await screen.findByRole("dialog"));
    // The dialog moves the focus once it is painted; typing starts after that.
    await waitFor(() =>
      expect(dialog.getByLabelText("How often")).toHaveFocus(),
    );
    await userEvent.type(dialog.getByLabelText("Name"), " Nightly ");
    await userEvent.click(dialog.getByRole("button", { name: "Add schedule" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent(
      "too many requests",
    );
    expect(api.createSyncJob.mock.calls[0][1].name).toBe("Nightly");
    await userEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("changes a schedule by replacing it with the same scope", async () => {
    setJobs(
      makeJob({
        collection_id: "col-1",
        external_source_id: "src-1",
        schedule: { type: "interval", interval_minutes: 90 },
      }),
    );
    renderPage();
    await click("button", 'Actions for "Every 90 minutes"');
    await click("button", "Change");
    const dialog = within(
      await screen.findByRole("dialog", { name: "Change the schedule" }),
    );
    // An interval outside the usual choices stays available.
    expect(dialog.getByLabelText("How often")).toHaveDisplayValue(
      "Every 90 minutes",
    );
    expect(dialog.getByLabelText("Name")).toHaveValue("Team wiki");
    await userEvent.selectOptions(
      dialog.getByLabelText("How often"),
      "Every day",
    );
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.updateSyncJobStatus).toHaveBeenCalledWith(
        "conn-1",
        "job-1",
        "disabled",
      ),
    );
    expect(api.createSyncJob).toHaveBeenCalledWith("conn-1", {
      name: "Team wiki",
      schedule: { type: "interval", interval_minutes: 1440 },
      external_source_id: "src-1",
      collection_id: "col-1",
    });
  });

  it("says when the replaced schedule is still there", async () => {
    setJobs(
      makeJob({ name: "Manual only", schedule: { type: "manual_only" } }),
    );
    api.updateSyncJobStatus.mockRejectedValue(new Error("offline"));
    renderPage();
    await click("button", 'Actions for "Manual only"');
    await click("button", "Change");
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByLabelText("Name")).toHaveValue("");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The new schedule was added, but the old one could not be removed.",
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.createSyncJob).toHaveBeenCalledTimes(1);
  });

  it("removes a schedule after a question and shows a failure there", async () => {
    api.updateSyncJobStatus.mockRejectedValueOnce(new Error("not now"));
    renderPage();
    await click("button", 'Actions for "Every hour"');
    await click("button", "Remove");
    const dialog = within(
      await screen.findByRole("dialog", { name: "Remove this schedule?" }),
    );
    expect(api.updateSyncJobStatus).not.toHaveBeenCalled();
    const confirm = dialog.getByRole("button", { name: "Remove" });
    await userEvent.click(confirm);
    expect(await dialog.findByText("not now")).toBeInTheDocument();
    await userEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("not now")).toBeNull();

    await click("button", 'Actions for "Every hour"');
    await click("button", "Remove");
    await userEvent.click(
      within(await screen.findByRole("dialog")).getByRole("button", {
        name: "Remove",
      }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.updateSyncJobStatus).toHaveBeenLastCalledWith(
      "conn-1",
      "job-1",
      "disabled",
    );
  });

  it("uses a removed schedule again and still syncs by hand with it", async () => {
    setJobs(makeJob({ status: "disabled" }));
    renderPage();
    await userEvent.click(await screen.findByText("Removed schedules (1)"));
    expect(screen.getByText("Every hour, Team wiki")).toBeInTheDocument();
    await click("button", "Use again");
    expect(api.updateSyncJobStatus).toHaveBeenCalledWith(
      "conn-1",
      "job-1",
      "active",
    );
    await click("button", "Sync now");
    expect(api.triggerSyncNow).toHaveBeenCalledWith("conn-1", "job-1");
  });

  it("starts nothing while the permissions are not confirmed", async () => {
    api.getPermissionReview.mockResolvedValue({ is_confirmed: false });
    setJobs(makeJob(), makeJob({ id: "job-2", status: "paused" }));
    renderPage();
    await screen.findByText(/Syncing waits until/);
    expect(screen.getByRole("button", { name: "Add schedule" })).toBeDisabled();
    const [on, off] = screen.getAllByRole("switch");
    expect(on).toBeEnabled();
    expect(off).toBeDisabled();
  });

  it("does not replace a schedule while a sync runs", async () => {
    setRuns(makeRun());
    renderPage();
    await screen.findByRole("button", { name: "Stop sync" });
    await click("button", 'Actions for "Every hour"');
    expect(
      screen.getByRole("button", { name: "Change when the sync is done" }),
    ).toBeDisabled();
  });
});

describe("stopping a sync", () => {
  it("asks first and then cancels the running sync", async () => {
    setRuns(makeRun());
    renderPage();
    await click("button", "Stop sync");
    const dialog = within(
      await screen.findByRole("dialog", { name: "Stop this sync?" }),
    );
    expect(api.cancelSyncRun).not.toHaveBeenCalled();
    setRuns(makeRun({ status: "cancelled" }));
    await userEvent.click(dialog.getByRole("button", { name: "Stop sync" }));
    expect(await screen.findByText("Cancelled")).toBeInTheDocument();
    expect(api.cancelSyncRun).toHaveBeenCalledWith("run-1");
    expect(screen.queryByRole("button", { name: "Stop sync" })).toBeNull();
  });

  it("shows why a sync could not be stopped", async () => {
    api.cancelSyncRun.mockRejectedValue(new Error("already finished"));
    setRuns(makeRun());
    renderPage();
    await click("button", "Stop sync");
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.click(dialog.getByRole("button", { name: "Stop sync" }));
    expect(await dialog.findByText("already finished")).toBeInTheDocument();
    await userEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("offers to stop a second sync in its row", async () => {
    setRuns(makeRun(), makeRun({ id: "run-2", status: "queued" }));
    renderPage();
    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: "Stop sync" })).toHaveLength(
        2,
      ),
    );
    const row = within(screen.getByRole("table")).getByRole("button", {
      name: "Stop sync",
    });
    await userEvent.click(row);
    await userEvent.click(
      within(await screen.findByRole("dialog")).getByRole("button", {
        name: "Stop sync",
      }),
    );
    expect(api.cancelSyncRun).toHaveBeenCalledWith("run-2");
  });

  it("does not offer a retry for a removed schedule", async () => {
    setJobs(makeJob({ status: "disabled" }));
    setRuns(makeRun({ status: "failed" }));
    renderPage();
    expect(await screen.findByText("Failed")).toBeInTheDocument();
    await screen.findByText("Removed schedules (1)");
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });
});
