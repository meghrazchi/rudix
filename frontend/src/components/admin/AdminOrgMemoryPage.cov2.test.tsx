import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminOrgMemoryPage } from "@/components/admin/AdminOrgMemoryPage";
import { ApiClientError } from "@/lib/api/errors";

const m = vi.hoisted(() => ({
  auth: { status: "authenticated", role: "admin" as string | null },
  list: vi.fn(),
  archive: vi.fn(),
  del: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state:
      m.auth.status === "authenticated"
        ? { status: "authenticated", session: { role: m.auth.role } }
        : { status: m.auth.status, session: null },
  }),
}));
vi.mock("@/lib/api/org-memory", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/org-memory")>()),
  adminListWorkflows: (p: unknown) => m.list(p),
  adminArchiveWorkflow: (id: string) => m.archive(id),
  adminDeleteWorkflow: (id: string) => m.del(id),
}));

function apiError(status: number) {
  return new ApiClientError({
    status,
    code: "unknown_error" as never,
    message: `m${status}`,
    details: null,
    requestId: null,
    userMessage: `user-${status}`,
    actionMessage: null,
    retryable: false,
  });
}

function wf(over: Record<string, unknown> = {}) {
  return {
    workflow_id: "w1",
    name: "Audit pack",
    description: "Reusable",
    workflow_type: "audit_evidence_pack",
    status: "active",
    steps: [{}, {}],
    role_scope: ["owner"],
    use_count: 3,
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminOrgMemoryPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.auth = { status: "authenticated", role: "admin" };
  m.list.mockResolvedValue({ items: [wf()], total: 1 });
});

describe("AdminOrgMemoryPage cov2", () => {
  it("does not fetch for unauthenticated or non-admin sessions", () => {
    m.auth = { status: "unauthenticated", role: null };
    const first = renderPage();
    expect(m.list).not.toHaveBeenCalled();
    first.unmount();
    m.auth = { status: "authenticated", role: "member" };
    renderPage();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("shows forbidden for denied lists and a message for other failures", async () => {
    m.list.mockRejectedValue(apiError(403));
    const first = renderPage();
    await screen.findByLabelText("Forbidden state");
    first.unmount();
    m.list.mockRejectedValue(apiError(500));
    renderPage();
    expect(
      await screen.findByText("Failed to load org memory workflows"),
    ).toBeInTheDocument();
  });

  it("renders status badges, role scopes, types and pluralised totals", async () => {
    m.list.mockResolvedValue({
      items: [
        wf(),
        wf({
          workflow_id: "w2",
          name: "Old",
          description: null,
          status: "archived",
          workflow_type: "custom",
          role_scope: null,
          steps: [],
        }),
      ],
      total: 2,
    });
    renderPage();
    await screen.findByText("Old");
    expect(screen.getByText("2 workflows")).toBeInTheDocument();
    expect(screen.getAllByText("Archived")).toHaveLength(2);
    expect(screen.getByText("All roles")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Archive" })).toHaveLength(1);
  });

  it("uses the singular label for one workflow", async () => {
    renderPage();
    expect(await screen.findByText("1 workflow")).toBeInTheDocument();
  });

  it("applies status, type and search filters", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Audit pack");
    await user.click(screen.getByRole("button", { name: "Archived" }));
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith({ status: "archived" }),
    );
    await user.click(screen.getByRole("button", { name: "All" }));
    await user.selectOptions(screen.getByRole("combobox"), "contract_review");
    fireEvent.change(screen.getByPlaceholderText("Search workflows…"), {
      target: { value: "  nda " },
    });
    await waitFor(() =>
      expect(m.list).toHaveBeenLastCalledWith({
        workflow_type: "contract_review",
        query: "nda",
      }),
    );
  });

  // Bug: AdminOrgMemoryPage.tsx line 208 returns <LoadingState /> whenever the
  // query key changes (isLoading is true for each new filter set), which
  // unmounts the search input after the first keystroke so typing is lost.
  it.fails(
    "keeps the search input mounted while typing a multi-character query",
    async () => {
      const user = userEvent.setup();
      renderPage();
      await screen.findByText("Audit pack");
      await user.type(screen.getByPlaceholderText("Search workflows…"), "nda");
      await waitFor(() =>
        expect(m.list).toHaveBeenLastCalledWith({ query: "nda" }),
      );
    },
  );

  it("shows the empty state and handles a missing list", async () => {
    m.list.mockResolvedValue({ items: [], total: 0 });
    const first = renderPage();
    await screen.findByText("No workflows match the current filters");
    first.unmount();
    m.list.mockResolvedValue(null);
    renderPage();
    await screen.findByText("No workflows match the current filters");
  });

  it("archives a workflow and tracks the pending row", async () => {
    const user = userEvent.setup();
    m.archive.mockReturnValue(new Promise(() => {}));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Archive" }));
    expect(m.archive).toHaveBeenCalledWith("w1");
    expect(
      await screen.findByRole("button", { name: "Archive" }),
    ).toBeDisabled();
  });

  it("confirms, cancels and performs deletes", async () => {
    const user = userEvent.setup();
    m.del.mockReturnValue(new Promise(() => {}));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Delete" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "Delete" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Delete" }));
    await user.click(screen.getByRole("button", { name: "Confirm delete" }));
    expect(m.del).toHaveBeenCalledWith("w1");
    expect(
      await screen.findByRole("button", { name: "Confirm delete" }),
    ).toBeDisabled();
  });
});
