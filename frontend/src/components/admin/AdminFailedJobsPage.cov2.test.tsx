import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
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

describe("AdminFailedJobsPage cov2", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setRole("admin");
    api.listFailedJobs.mockResolvedValue(list([job("j1"), job("j2")]));
  });

  it("renders status badges, unknown values and placeholders in the table", async () => {
    api.listFailedJobs.mockResolvedValue(
      list([
        job("a", { status: "retrying", created_at: "not-a-date" }),
        job("b", {
          status: "cancelled",
          error_code: null,
          job_type: "mystery",
        }),
        job("c", { status: "weird" }),
      ]),
    );
    renderPage();
    await screen.findByText("app.tasks.a");
    const table = screen.getByRole("table");
    expect(within(table).getByText("retrying")).toHaveClass("bg-amber-100");
    expect(within(table).getByText("cancelled")).toHaveClass("bg-slate-200");
    expect(within(table).getByText("weird")).toHaveClass("bg-slate-100");
    expect(screen.getByText("mystery")).toBeInTheDocument();
    expect(screen.getByText("not-a-date")).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(1);
  });

  it("deselects the whole page after selecting it", async () => {
    renderPage();
    await screen.findByText("app.tasks.j1");
    const all = screen.getByLabelText("Select all on page");
    fireEvent.click(all);
    expect(
      screen.getByRole("button", { name: "Bulk retry (2)" }),
    ).toBeInTheDocument();
    fireEvent.click(all);
    expect(screen.queryByText(/Bulk retry/)).not.toBeInTheDocument();
  });

  it("shows the retrying label while a bulk retry is pending", async () => {
    api.bulkRetryFailedJobs.mockReturnValue(new Promise(() => {}));
    renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getByLabelText("Select job j1"));
    fireEvent.click(screen.getByRole("button", { name: "Bulk retry (1)" }));
    expect(
      await screen.findByRole("button", { name: "Retrying…" }),
    ).toBeDisabled();
  });

  it("shows placeholders for a job without queue or error code and retries detail loading", async () => {
    api.getFailedJob.mockRejectedValueOnce(new Error("detail down"));
    renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    const dialog = await screen.findByRole("dialog");
    const retry = await within(dialog).findByRole("button", {
      name: /retry|try again/i,
    });
    api.getFailedJob.mockResolvedValue(
      detail("j1", {
        queue_name: null,
        error_code: null,
        last_attempted_at: "2026-06-02T00:00:00Z",
        audit_log: [
          {
            id: "a2",
            action: "cancelled",
            performed_by_id: null,
            note: null,
            created_at: "2026-06-02T00:00:00Z",
          },
        ],
      }),
    );
    fireEvent.click(retry);
    expect(await screen.findByText("cancelled")).toBeInTheDocument();
    expect(screen.queryByText(/^\(/)).toBeNull();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(2);
  });

  it("shows pending labels and error notices for drawer actions", async () => {
    api.getFailedJob.mockResolvedValue(detail("j1"));
    api.retryFailedJob.mockReturnValue(new Promise(() => {}));
    const first = renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    await screen.findByText("Traceback-free failure text");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(
      await screen.findByRole("button", { name: "Retrying…" }),
    ).toBeDisabled();
    first.unmount();

    api.cancelFailedJob.mockRejectedValue(new Error("cancel boom"));
    const second = renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    await screen.findByText("Traceback-free failure text");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("cancel boom")).toBeInTheDocument();
    second.unmount();

    api.resolveFailedJob.mockRejectedValue(new Error("resolve boom"));
    renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    await screen.findByText("Traceback-free failure text");
    fireEvent.click(screen.getByRole("button", { name: "Mark resolved" }));
    expect(await screen.findByText("resolve boom")).toBeInTheDocument();
  });

  it("shows cancelling and resolving labels while those requests are pending", async () => {
    api.getFailedJob.mockResolvedValue(detail("j1"));
    api.cancelFailedJob.mockReturnValue(new Promise(() => {}));
    const first = renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    await screen.findByText("Traceback-free failure text");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(
      await screen.findByRole("button", { name: "Cancelling…" }),
    ).toBeDisabled();
    first.unmount();

    api.resolveFailedJob.mockReturnValue(new Promise(() => {}));
    renderPage();
    await screen.findByText("app.tasks.j1");
    fireEvent.click(screen.getAllByRole("button", { name: "View" })[0]);
    await screen.findByText("Traceback-free failure text");
    fireEvent.click(screen.getByRole("button", { name: "Mark resolved" }));
    expect(
      await screen.findByRole("button", { name: "Resolving…" }),
    ).toBeDisabled();
  });
});
