import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminFailedJobsPage } from "@/components/admin/AdminFailedJobsPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  role: "admin",
  list: vi.fn(),
  get: vi.fn(),
  retry: vi.fn(),
  cancel: vi.fn(),
  resolve: vi.fn(),
  bulk: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: { session: { role: m.role } } }),
}));
vi.mock("@/lib/api/failed-jobs", () => ({
  listFailedJobs: (query: unknown) => m.list(query),
  getFailedJob: (id: string) => m.get(id),
  retryFailedJob: (id: string) => m.retry(id),
  cancelFailedJob: (id: string) => m.cancel(id),
  resolveFailedJob: (id: string) => m.resolve(id),
  bulkRetryFailedJobs: (ids: string[]) => m.bulk(ids),
}));

const job = (over: Record<string, unknown> = {}) => ({
  id: "j1",
  task_name: "documents.process",
  job_type: "extraction",
  status: "failed",
  queue_name: null,
  error_code: "TIMEOUT",
  attempt_count: 3,
  is_retryable: true,
  entity_type: null,
  entity_id: null,
  last_attempted_at: "2026-06-01T00:00:00Z",
  resolved_at: null,
  created_at: "2026-06-01T00:00:00Z",
  error_message: null,
  audit_log: [],
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

beforeEach(() => {
  vi.resetAllMocks();
  m.role = "admin";
  m.list.mockResolvedValue({ items: [job()], total: 1 });
  m.get.mockResolvedValue(job());
});

describe("list of failed jobs", () => {
  it("is for owners and admins", () => {
    m.role = "member";
    renderWithProviders(<AdminFailedJobsPage />);
    expect(screen.getByText("Admin access restricted")).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("names jobs and states, unknown ones as they are", async () => {
    m.list.mockResolvedValue({
      items: [
        job(),
        job({
          id: "j2",
          job_type: "new_kind",
          status: "resolved",
          error_code: null,
        }),
      ],
      total: 2,
    });
    renderWithProviders(<AdminFailedJobsPage />);
    const row = within(
      (await screen.findByText("Reading a document")).closest("tr")!,
    );
    for (const text of ["Failed", "TIMEOUT", "3"]) {
      expect(row.getByText(text)).toBeInTheDocument();
    }
    const other = within(screen.getByText("new kind").closest("tr")!);
    expect(other.getByText("Done")).toBeInTheDocument();
    expect(other.queryByRole("button", { name: /Actions/ })).toBeNull();
    press("Columns");
    fireEvent.click(screen.getByRole("checkbox", { name: "Task name" }));
    expect(row.getByText("documents.process")).toBeInTheDocument();
  });

  it("filters on the server from the first page", async () => {
    m.list.mockImplementation(async (query: { page: number }) => ({
      items: [job({ error_code: `Page ${query.page}` })],
      total: 30,
    }));
    renderWithProviders(<AdminFailedJobsPage />);
    await screen.findByText("Page 1");
    press("Next page");
    await screen.findByText("Page 2");
    type("Status", "failed");
    type("Job", "reindex");
    press("Filters");
    type("New attempt", "yes");
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith({
        page: 1,
        page_size: 25,
        status: "failed",
        job_type: "reindex",
        retryable_only: true,
      }),
    );
  });

  it("shows an error with retry, then the empty list", async () => {
    m.list.mockRejectedValueOnce(apiError(500, "Jobs are down"));
    m.list.mockResolvedValueOnce({ items: [], total: 0 });
    renderWithProviders(<AdminFailedJobsPage />);
    await screen.findByText("Jobs are down");
    press("Retry");
    expect(await screen.findByText("No failed jobs")).toBeInTheDocument();
  });

  it("tries several jobs again and names the ones left out", async () => {
    m.bulk.mockRejectedValueOnce(apiError(500, "Queue is down"));
    m.bulk.mockResolvedValueOnce({ queued: ["j1"], skipped: [] });
    m.bulk.mockResolvedValueOnce({ queued: [], skipped: ["j1"] });
    renderWithProviders(<AdminFailedJobsPage />);
    await screen.findByText("Reading a document");
    const select = () =>
      screen.getByRole("checkbox", { name: /Reading a document/ });
    fireEvent.click(select());
    press("Try again");
    expect(await screen.findByRole("alert")).toHaveTextContent("Queue is down");
    press("Dismiss");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    press("Try again");
    expect(await screen.findByRole("status")).toHaveTextContent(
      "1 job is tried again.",
    );
    expect(select()).not.toBeChecked();
    expect(m.bulk).toHaveBeenLastCalledWith(["j1"]);
    press("Dismiss");
    fireEvent.click(select());
    press("Try again");
    expect(await screen.findByText(/1 was left out/)).toBeInTheDocument();
  });

  it("offers the steps a job allows", async () => {
    m.list.mockResolvedValue({
      items: [job({ is_retryable: false })],
      total: 1,
    });
    m.cancel.mockRejectedValueOnce(apiError(500, "Not stopped"));
    renderWithProviders(<AdminFailedJobsPage />);
    await openRowMenu();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    press("Stop");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not stopped");
    press("Dismiss");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    await chooseRowAction("Mark as done");
    await waitFor(() => expect(m.resolve).toHaveBeenCalledWith("j1"));
    await waitFor(() => expect(m.list).toHaveBeenCalledTimes(2));
  });
});

describe("one job", () => {
  const open = async () => {
    renderWithProviders(<AdminFailedJobsPage />);
    fireEvent.click(await screen.findByText("Reading a document"));
    return within(screen.getByRole("dialog"));
  };

  it("shows why it failed and what was tried", async () => {
    m.get.mockResolvedValue(
      job({
        status: "cancelled",
        is_retryable: false,
        error_code: null,
        queue_name: "documents",
        entity_type: "document",
        entity_id: "d1",
        resolved_at: "2026-06-02T00:00:00Z",
        error_message: "Took too long",
        audit_log: [
          { id: "a", action: "cancel", note: "by hand", created_at: null },
          { id: "b", action: "other_step", note: null, created_at: null },
        ],
      }),
    );
    const drawer = await open();
    for (const text of [
      "Took too long",
      "documents",
      "Related document",
      "d1",
      "Stopped (by hand)",
      "other step",
      /cannot be repeated safely/,
    ]) {
      expect(await drawer.findByText(text)).toBeInTheDocument();
    }
    expect(drawer.queryByRole("button", { name: "Stop" })).toBeNull();
    expect(
      drawer.getByRole("button", { name: "Mark as done" }),
    ).toBeInTheDocument();
  });

  it("runs a step, shows its error, forgets it when closed", async () => {
    m.retry.mockRejectedValueOnce(apiError(409, "Already running"));
    const drawer = await open();
    fireEvent.click(await drawer.findByRole("button", { name: "Try again" }));
    expect(await drawer.findByRole("alert")).toHaveTextContent(
      "Already running",
    );
    fireEvent.click(drawer.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(m.get).toHaveBeenCalledTimes(2));
    expect(m.retry).toHaveBeenLastCalledWith("j1");
    fireEvent.click(drawer.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("allows one step at a time", async () => {
    m.cancel.mockReturnValue(new Promise(() => {}));
    const drawer = await open();
    fireEvent.click(await drawer.findByRole("button", { name: "Stop" }));
    await waitFor(() =>
      expect(drawer.getByRole("button", { name: "Try again" })).toBeDisabled(),
    );
  });

  it("shows a failed load with retry", async () => {
    m.get.mockRejectedValueOnce(apiError(500, "No details"));
    const drawer = await open();
    await drawer.findByText("No details");
    expect(drawer.getByText("Job detail")).toBeInTheDocument();
    fireEvent.click(drawer.getByRole("button", { name: "Retry" }));
    expect(await drawer.findByText("TIMEOUT")).toBeInTheDocument();
  });
});
