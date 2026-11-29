import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorSyncPanel } from "@/components/connectors/ConnectorSyncPanel";
import type { SyncJob, SyncRun } from "@/lib/api/connector-sync";

const api = vi.hoisted(() => ({
  listSyncJobs: vi.fn(),
  listSyncRuns: vi.fn(),
  createSyncJob: vi.fn(),
  updateSyncJobStatus: vi.fn(),
  triggerSyncNow: vi.fn(),
  cancelSyncRun: vi.fn(),
  getPermissionReview: vi.fn(),
}));

vi.mock("@/lib/api/connector-sync", () => ({
  listSyncJobs: (...a: unknown[]) => api.listSyncJobs(...a),
  listSyncRuns: (...a: unknown[]) => api.listSyncRuns(...a),
  createSyncJob: (...a: unknown[]) => api.createSyncJob(...a),
  updateSyncJobStatus: (...a: unknown[]) => api.updateSyncJobStatus(...a),
  triggerSyncNow: (...a: unknown[]) => api.triggerSyncNow(...a),
  cancelSyncRun: (...a: unknown[]) => api.cancelSyncRun(...a),
}));

vi.mock("@/lib/api/connectors", () => ({
  getPermissionReview: (...a: unknown[]) => api.getPermissionReview(...a),
}));

function makeJob(overrides: Partial<SyncJob> = {}): SyncJob {
  return {
    id: "job-1",
    organization_id: "org-1",
    connection_id: "conn-1",
    external_source_id: null,
    collection_id: null,
    name: "Hourly sync",
    status: "active",
    schedule: { type: "interval", interval_minutes: 15 },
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
    completed_at: "2026-11-01T10:00:40Z",
    items_seen: 1,
    items_upserted: 1,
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

const jobs = (items: SyncJob[]) =>
  api.listSyncJobs.mockResolvedValue({ items, total: items.length });
const runs = (items: SyncRun[]) =>
  api.listSyncRuns.mockResolvedValue({ items, total: items.length });

function renderPanel() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ConnectorSyncPanel connectionId="conn-1" />
    </QueryClientProvider>,
  );
}

async function clickWhenEnabled(name: string) {
  const button = await screen.findByRole("button", { name });
  await waitFor(() => expect(button).toBeEnabled());
  await userEvent.click(button);
}

beforeEach(() => {
  vi.clearAllMocks();
  jobs([]);
  runs([]);
  api.getPermissionReview.mockResolvedValue({ is_confirmed: true });
  api.createSyncJob.mockResolvedValue(makeJob());
  api.updateSyncJobStatus.mockResolvedValue(makeJob());
  api.triggerSyncNow.mockResolvedValue({});
  api.cancelSyncRun.mockResolvedValue(makeRun());
});

describe("ConnectorSyncPanel permission gate", () => {
  it("blocks syncing until the review is confirmed", async () => {
    jobs([makeJob()]);
    api.getPermissionReview.mockResolvedValue({ is_confirmed: false });
    renderPanel();

    expect(
      await screen.findByTestId("permission-review-gate"),
    ).toBeInTheDocument();
    const sync = await screen.findByRole("button", { name: "Sync now" });
    expect(sync).toBeDisabled();
    expect(sync).toHaveAttribute(
      "title",
      "Confirm permission review before syncing",
    );
  });
});

describe("ConnectorSyncPanel actions", () => {
  it("triggers the active job and reloads the runs", async () => {
    jobs([makeJob()]);
    renderPanel();
    await clickWhenEnabled("Sync now");

    expect(api.triggerSyncNow).toHaveBeenCalledWith("conn-1", "job-1");
    await waitFor(() => expect(api.listSyncRuns).toHaveBeenCalledTimes(2));
  });

  it("shows the queuing label while the trigger is pending", async () => {
    jobs([makeJob()]);
    api.triggerSyncNow.mockReturnValue(new Promise(() => {}));
    renderPanel();
    await clickWhenEnabled("Sync now");
    expect(
      await screen.findByRole("button", { name: "Queuing…" }),
    ).toBeDisabled();
  });

  it("shows the error of a failed trigger", async () => {
    jobs([makeJob()]);
    api.triggerSyncNow.mockRejectedValue(new Error("trigger failed"));
    renderPanel();
    await clickWhenEnabled("Sync now");
    expect(await screen.findByText("trigger failed")).toBeInTheDocument();
  });

  it("pauses an active job and reloads the jobs", async () => {
    jobs([makeJob()]);
    renderPanel();
    await clickWhenEnabled("Pause");

    expect(api.updateSyncJobStatus).toHaveBeenCalledWith(
      "conn-1",
      "job-1",
      "paused",
    );
    await waitFor(() => expect(api.listSyncJobs).toHaveBeenCalledTimes(2));
  });

  it("resumes a paused job and shows a failure", async () => {
    jobs([makeJob({ status: "paused" })]);
    api.updateSyncJobStatus.mockRejectedValue(new Error("resume failed"));
    renderPanel();
    await clickWhenEnabled("Resume");

    expect(api.updateSyncJobStatus).toHaveBeenCalledWith(
      "conn-1",
      "job-1",
      "active",
    );
    expect(await screen.findByText("resume failed")).toBeInTheDocument();
  });

  it("cancels a running run and reloads the runs", async () => {
    runs([makeRun({ status: "running", completed_at: null })]);
    renderPanel();
    await clickWhenEnabled("Cancel");

    expect(api.cancelSyncRun).toHaveBeenCalledWith("run-1");
    await waitFor(() => expect(api.listSyncRuns).toHaveBeenCalledTimes(2));
  });

  it("shows the error of a failed cancel", async () => {
    runs([makeRun({ status: "queued", completed_at: null })]);
    api.cancelSyncRun.mockRejectedValue(new Error("cancel failed"));
    renderPanel();
    await clickWhenEnabled("Cancel");
    expect(await screen.findByText("cancel failed")).toBeInTheDocument();
  });

  it("creates a default hourly schedule when the name is blank", async () => {
    renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Add schedule" }));
    await userEvent.type(screen.getByPlaceholderText("Schedule name"), "   ");
    await userEvent.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() =>
      expect(api.createSyncJob).toHaveBeenCalledWith("conn-1", {
        name: "Default sync",
        schedule: { type: "interval", interval_minutes: 60 },
      }),
    );
    await waitFor(() =>
      expect(
        screen.queryByPlaceholderText("Schedule name"),
      ).not.toBeInTheDocument(),
    );
    await waitFor(() => expect(api.listSyncJobs).toHaveBeenCalledTimes(2));
  });

  it("keeps the form open with the typed name when creation fails", async () => {
    api.createSyncJob.mockRejectedValue(new Error("create failed"));
    renderPanel();
    await userEvent.click(screen.getByRole("button", { name: "Add schedule" }));
    await userEvent.type(
      screen.getByPlaceholderText("Schedule name"),
      " Nightly ",
    );
    await userEvent.click(screen.getByRole("button", { name: "Create" }));

    expect(await screen.findByText("create failed")).toBeInTheDocument();
    expect(api.createSyncJob).toHaveBeenCalledWith(
      "conn-1",
      expect.objectContaining({ name: "Nightly" }),
    );
    expect(screen.getByPlaceholderText("Schedule name")).toHaveValue(
      " Nightly ",
    );

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(
      screen.queryByPlaceholderText("Schedule name"),
    ).not.toBeInTheDocument();
  });
});

describe("ConnectorSyncPanel rows", () => {
  it("shows loading states while jobs and runs load", () => {
    api.listSyncJobs.mockReturnValue(new Promise(() => {}));
    api.listSyncRuns.mockReturnValue(new Promise(() => {}));
    renderPanel();
    expect(screen.getByText("Loading schedules…")).toBeInTheDocument();
    expect(screen.getByText("Loading runs…")).toBeInTheDocument();
  });

  it("describes schedules with defaults, custom types and last run", async () => {
    jobs([
      makeJob({ schedule: { type: "interval" } }),
      makeJob({
        id: "job-2",
        name: "Manual",
        status: "disabled",
        schedule: { type: "manual_only" },
        last_run_at: "2026-11-02T10:00:00Z",
      }),
    ]);
    renderPanel();

    expect(await screen.findByText("Every 60 min")).toBeInTheDocument();
    const lastRun = new Date("2026-11-02T10:00:00Z").toLocaleString();
    expect(
      screen.getByText(
        `manual_only · Last run ${lastRun}`.replace(/\s+/g, " "),
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Resume" })).toBeNull();
  });

  it("formats run durations, unknown statuses and missing start times", async () => {
    runs([
      makeRun({ id: "a" }),
      makeRun({ id: "b", completed_at: "2026-11-01T10:03:07Z" }),
      makeRun({
        id: "c",
        status: "weird" as SyncRun["status"],
        started_at: null,
        completed_at: null,
        error_message: "Boom",
      }),
    ]);
    renderPanel();

    expect(await screen.findByText("40s")).toBeInTheDocument();
    expect(screen.getByText("3m 7s")).toBeInTheDocument();
    expect(screen.getByText("weird")).toHaveClass("bg-[#e4e1ee]");
    expect(screen.getAllByText("—")).toHaveLength(2);
    expect(screen.getByTitle("Boom")).toHaveTextContent("⚠");
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
  });

  it("measures an unfinished run against the current time", async () => {
    runs([
      makeRun({
        status: "running",
        started_at: new Date(Date.now() - 10_000).toISOString(),
        completed_at: null,
      }),
    ]);
    renderPanel();
    expect(await screen.findByText(/^1\ds$/)).toBeInTheDocument();
  });
});
