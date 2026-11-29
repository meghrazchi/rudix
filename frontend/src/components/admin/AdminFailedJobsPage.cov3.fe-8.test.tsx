import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AdminFailedJobsPage } from "@/components/admin/AdminFailedJobsPage";

const getFailedJob = vi.hoisted(() => vi.fn(async () => null));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "u1",
        organizationId: "org-1",
        organizationName: "Org",
        role: "admin",
        email: "a@example.com",
      },
    },
  }),
}));
vi.mock("@/lib/api/failed-jobs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/failed-jobs")>()),
  getFailedJob,
  listFailedJobs: vi.fn(async () => ({
    items: [
      {
        id: "j1",
        organization_id: "org-1",
        task_id: "task-j1",
        task_name: "app.tasks.j1",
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
      },
    ],
    total: 1,
    page: 1,
    page_size: 25,
  })),
}));

describe("AdminFailedJobsPage drawer without a job", () => {
  it("shows only the drawer header", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminFailedJobsPage />
      </QueryClientProvider>,
    );
    await userEvent.click(await screen.findByRole("button", { name: "View" }));
    const dialog = screen.getByRole("dialog");
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(getFailedJob).toHaveBeenCalledWith("j1");
    expect(within(dialog).getByText("Job detail")).toBeInTheDocument();
    expect(within(dialog).queryByText("app.tasks.j1")).toBeNull();
    expect(within(dialog).queryByRole("button", { name: "Retry" })).toBeNull();
  });
});
