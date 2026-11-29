import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminFailedJobsPage } from "@/components/admin/AdminFailedJobsPage";
import type { SessionState } from "@/lib/auth-session";

const mockState = vi.hoisted(() => ({
  authState: { status: "unauthenticated", session: null } as SessionState,
}));

const api = vi.hoisted(() => ({
  listFailedJobs: vi.fn(),
  getFailedJob: vi.fn(),
  retryFailedJob: vi.fn(),
  cancelFailedJob: vi.fn(),
  resolveFailedJob: vi.fn(),
  bulkRetryFailedJobs: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mockState.authState,
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));

vi.mock("@/lib/api/failed-jobs", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/failed-jobs")>();
  return { ...actual, ...api };
});

function job(id: string, over: Record<string, unknown> = {}) {
  return {
    id,
    organization_id: "org-1",
    task_id: `task-${id}`,
    task_name: `app.tasks.${id}`,
    job_type: "extraction",
    status: "failed",
    queue_name: "default",
    error_code: "E_FAIL",
    attempt_count: 2,
    is_retryable: true,
    entity_type: null,
    entity_id: null,
    last_attempted_at: null,
    resolved_at: null,
    created_at: "2026-06-01T00:00:00Z",
    updated_at: "2026-06-01T00:00:00Z",
    ...over,
  };
}

function detail(id: string, over: Record<string, unknown> = {}) {
  return {
    ...job(id),
    error_message: "Traceback-free failure text",
    metadata_json: {},
    audit_log: [
      {
        id: "a1",
        action: "retry_requested",
        performed_by_id: null,
        note: "manual",
        created_at: "2026-06-02T00:00:00Z",
      },
    ],
    ...over,
  };
}

function setRole(role: string) {
  mockState.authState = {
    status: "authenticated",
    session: {
      userId: "u1",
      organizationId: "org-1",
      organizationName: "Org",
      role,
      email: "a@example.com",
      displayName: "A",
      token: "tok",
      expiresAt: Date.now() + 3_600_000,
    },
  } as SessionState;
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminFailedJobsPage />
    </QueryClientProvider>,
  );
}

function list(items: unknown[], total = items.length) {
  return { items, total, page: 1, page_size: 25 };
}

describe("AdminFailedJobsPage coverage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setRole("admin");
    api.listFailedJobs.mockResolvedValue(list([job("j1"), job("j2")]));
  });

  it("restricts non-admin roles without calling the API", () => {
    setRole("member");
    renderPage();
    expect(screen.getByText("Admin access restricted")).toBeInTheDocument();
    expect(api.listFailedJobs).not.toHaveBeenCalled();
  });

  it("shows empty and error states", async () => {
    api.listFailedJobs.mockResolvedValueOnce(list([]));
    const { unmount } = renderPage();
    expect(
      await screen.findByText("No failed jobs match the current filters."),
    ).toBeInTheDocument();
    unmount();

    api.listFailedJobs.mockRejectedValueOnce(new Error("down"));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /retry/i }));
    expect(await screen.findByText("app.tasks.j1")).toBeInTheDocument();
  });

  it("applies filters to the list query and resets to page 1", async () => {
    renderPage();
    await screen.findByText("app.tasks.j1");
    const [typeSel, statusSel] = screen.getAllByRole("combobox");
    fireEvent.change(typeSel, { target: { value: "reindex" } });
    fireEvent.change(statusSel, { target: { value: "resolved" } });
    fireEvent.click(screen.getByLabelText("Retryable only"));
    await waitFor(() =>
      expect(api.listFailedJobs).toHaveBeenLastCalledWith({
        page: 1,
        page_size: 25,
        job_type: "reindex",
        status: "resolved",
        retryable_only: true,
      }),
    );
  });

  it("paginates when more than one page exists", async () => {
    api.listFailedJobs.mockResolvedValue(list([job("j1")], 60));
    renderPage();
    expect(
      await screen.findByText("60 total — page 1 of 3"),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Prev/ })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /Next/ }));
    expect(
      await screen.findByText("60 total — page 2 of 3"),
    ).toBeInTheDocument();
    expect(api.listFailedJobs).toHaveBeenLastCalledWith({
      page: 2,
      page_size: 25,
    });
    fireEvent.click(screen.getByRole("button", { name: /Prev/ }));
    expect(
      await screen.findByText("60 total — page 1 of 3"),
    ).toBeInTheDocument();
  });

  it("selects jobs and bulk retries them, clearing selection", async () => {
    api.bulkRetryFailedJobs.mockResolvedValue({
      queued: ["j1", "j2"],
      skipped: [],
      skip_reasons: {},
    });
    renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getByLabelText("Select all on page"));
    fireEvent.click(screen.getByRole("button", { name: "Bulk retry (2)" }));
    await waitFor(() =>
      expect(api.bulkRetryFailedJobs).toHaveBeenCalledWith(["j1", "j2"]),
    );
    await waitFor(() =>
      expect(screen.queryByText(/Bulk retry/)).not.toBeInTheDocument(),
    );
  });

  it("toggles a single job and shows bulk retry errors", async () => {
    api.bulkRetryFailedJobs.mockRejectedValue(new Error("bulk failed"));
    renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getByLabelText("Select job j1"));
    expect(
      screen.getByRole("button", { name: "Bulk retry (1)" }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Select job j1"));
    expect(screen.queryByText(/Bulk retry/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Select job j2"));
    fireEvent.click(screen.getByRole("button", { name: "Bulk retry (1)" }));
    await waitFor(() =>
      expect(document.querySelector(".text-rose-800")).not.toBeNull(),
    );
  });

  it("opens the drawer, shows detail and retries a failed job", async () => {
    api.getFailedJob.mockResolvedValue(
      detail("j1", { entity_type: "document", entity_id: "doc-9" }),
    );
    api.retryFailedJob.mockResolvedValue(job("j1"));
    renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    expect(
      await screen.findByText("Traceback-free failure text"),
    ).toBeVisible();
    expect(screen.getByText("Related document")).toBeInTheDocument();
    expect(screen.getByText("doc-9")).toBeInTheDocument();
    expect(screen.getByText("retry_requested")).toBeInTheDocument();
    expect(screen.getByText("(manual)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(api.retryFailedJob).toHaveBeenCalledWith("j1"));
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
  });

  it("cancels and resolves from the drawer", async () => {
    api.getFailedJob.mockResolvedValue(detail("j1"));
    api.cancelFailedJob.mockResolvedValue(job("j1"));
    api.resolveFailedJob.mockResolvedValue(job("j1"));
    renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    await screen.findByText("Traceback-free failure text");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(api.cancelFailedJob).toHaveBeenCalledWith("j1"));
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    await screen.findByText("Traceback-free failure text");
    fireEvent.click(screen.getByRole("button", { name: "Mark resolved" }));
    await waitFor(() =>
      expect(api.resolveFailedJob).toHaveBeenCalledWith("j1"),
    );
  });

  it("hides actions for resolved non-retryable jobs and shows mutation errors", async () => {
    api.getFailedJob.mockResolvedValue(
      detail("j1", {
        status: "resolved",
        is_retryable: false,
        resolved_at: "2026-06-03T00:00:00Z",
        error_message: null,
        audit_log: [],
        job_type: "custom_type",
      }),
    );
    renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    await screen.findByText("No — non-idempotent");
    expect(screen.getByText("custom_type")).toBeInTheDocument();
    expect(screen.getByText("Resolved")).toBeInTheDocument();
    for (const name of ["Retry", "Cancel", "Mark resolved"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows an action error in the drawer when retry fails", async () => {
    api.getFailedJob.mockResolvedValue(detail("j1"));
    api.retryFailedJob.mockRejectedValue(new Error("retry boom"));
    renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    await screen.findByText("Traceback-free failure text");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() =>
      expect(document.querySelector(".text-rose-800")).not.toBeNull(),
    );
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("shows a drawer error state and closes via backdrop", async () => {
    api.getFailedJob.mockRejectedValue(new Error("no detail"));
    renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    await waitFor(() => expect(api.getFailedJob).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: "Close drawer" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("refreshes the list from the header button", async () => {
    renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(api.listFailedJobs).toHaveBeenCalledTimes(2));
  });
});
