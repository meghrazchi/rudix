import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminQuotasPage } from "@/components/admin/AdminQuotasPage";
import type { SessionState } from "@/lib/auth-session";

const mockState = vi.hoisted(() => ({
  authState: { status: "unauthenticated", session: null } as SessionState,
}));

const api = vi.hoisted(() => ({
  getAdminQuotaUsage: vi.fn(),
  getQuotaPolicy: vi.fn(),
  listQuotaOverrides: vi.fn(),
  listQuotaChangeLog: vi.fn(),
  updateQuotaPolicy: vi.fn(),
  resetQuotaPolicy: vi.fn(),
  createQuotaOverride: vi.fn(),
  deleteQuotaOverride: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mockState.authState,
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));

vi.mock("@/lib/api/quotas", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/quotas")>();
  return { ...actual, ...api };
});

function usageItem(over: Record<string, unknown>) {
  return {
    quota_type: "uploads",
    current_value: 10,
    soft_limit: null,
    hard_limit: 100,
    reset_window: "per_day",
    next_reset_at: null,
    near_limit: false,
    over_soft_limit: false,
    over_hard_limit: false,
    ...over,
  };
}

const DASHBOARD = {
  organization_id: "org-1",
  policy_version: 3,
  has_overages: true,
  checked_at: "2026-06-01T00:00:00Z",
  quota_usage: [
    usageItem({
      quota_type: "uploads",
      current_value: 120,
      hard_limit: 100,
      over_hard_limit: true,
    }),
    usageItem({
      quota_type: "questions",
      current_value: 50,
      soft_limit: 40,
      hard_limit: 200,
      over_soft_limit: true,
    }),
    usageItem({
      quota_type: "tokens",
      current_value: 85,
      hard_limit: 100,
      near_limit: true,
    }),
    usageItem({ quota_type: "seats", current_value: 1, hard_limit: 100 }),
    usageItem({
      quota_type: "api_calls",
      current_value: 5,
      hard_limit: null,
      soft_limit: null,
    }),
  ],
};

const POLICY = {
  organization_id: "org-1",
  version: 3,
  updated_by_id: null,
  updated_at: "2026-06-01T00:00:00Z",
  limits: {
    uploads: { soft_limit: 50, hard_limit: 100, reset_window: "per_month" },
  },
};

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
      <AdminQuotasPage />
    </QueryClientProvider>,
  );
}

describe("AdminQuotasPage cov2", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setRole("owner");
    api.getAdminQuotaUsage.mockResolvedValue(DASHBOARD);
    api.getQuotaPolicy.mockResolvedValue(POLICY);
    api.listQuotaOverrides.mockResolvedValue({
      items: [
        {
          override_id: "ov-1",
          organization_id: "org-1",
          quota_type: "uploads",
          target_user_id: "abcdef12-3456",
          hard_limit_override: 500,
          reason: "Launch week",
          created_by_id: null,
          expires_at: "2026-07-01T00:00:00Z",
          created_at: "2026-06-01T00:00:00Z",
        },
        {
          override_id: "ov-2",
          organization_id: "org-1",
          quota_type: "tokens",
          target_user_id: null,
          hard_limit_override: null,
          reason: "Pilot",
          created_by_id: null,
          expires_at: null,
          created_at: "2026-06-01T00:00:00Z",
        },
      ],
      total: 2,
    });
    api.listQuotaChangeLog.mockResolvedValue({
      items: [
        {
          entry_id: "e1",
          organization_id: "org-1",
          version_number: 2,
          policy_snapshot: {},
          change_note: "Raised uploads",
          changed_by_id: null,
          created_at: "2026-06-01T00:00:00Z",
        },
        {
          entry_id: "e2",
          organization_id: "org-1",
          version_number: 1,
          policy_snapshot: {},
          change_note: null,
          changed_by_id: null,
          created_at: "2026-05-01T00:00:00Z",
        },
      ],
      total: 2,
    });
  });

  it("shows mutation errors and pending labels for limit edits", async () => {
    api.updateQuotaPolicy.mockRejectedValueOnce(new Error("limit rejected"));
    renderPage();
    await screen.findByText("Quotas & Rate Limits");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(screen.getByRole("button", { name: "Save limit" }));
    expect(await screen.findByText("limit rejected")).toBeInTheDocument();
    api.updateQuotaPolicy.mockReturnValue(new Promise(() => {}));
    fireEvent.click(screen.getByRole("button", { name: "Save limit" }));
    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("shows reset errors and the resetting label", async () => {
    api.resetQuotaPolicy.mockRejectedValueOnce(new Error("reset denied"));
    renderPage();
    await screen.findByText("Quotas & Rate Limits");
    fireEvent.click(screen.getByRole("button", { name: "Reset to defaults" }));
    fireEvent.click(
      screen.getAllByRole("button", { name: "Reset to defaults" })[1],
    );
    expect(await screen.findByText("reset denied")).toBeInTheDocument();
    api.resetQuotaPolicy.mockReturnValue(new Promise(() => {}));
    fireEvent.click(
      screen.getAllByRole("button", { name: "Reset to defaults" })[1],
    );
    expect(
      await screen.findByRole("button", { name: "Resetting…" }),
    ).toBeDisabled();
  });

  it("sends an expiry date and surfaces override errors", async () => {
    api.createQuotaOverride.mockRejectedValueOnce(
      new Error("override refused"),
    );
    renderPage();
    await screen.findByText("Quotas & Rate Limits");
    fireEvent.click(screen.getByRole("button", { name: "Add override" }));
    fireEvent.change(screen.getByPlaceholderText("Required"), {
      target: { value: "Event" },
    });
    const expiry = document.querySelector(
      'input[type="date"], input[type="datetime-local"]',
    ) as HTMLInputElement;
    fireEvent.change(expiry, {
      target: {
        value: expiry.type === "date" ? "2026-12-31" : "2026-12-31T10:00",
      },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create override" }));
    expect(await screen.findByText("override refused")).toBeInTheDocument();
    expect(api.createQuotaOverride.mock.calls[0][0].expires_at).toEqual(
      expect.stringContaining("2026-12-31"),
    );
    api.createQuotaOverride.mockReturnValue(new Promise(() => {}));
    fireEvent.click(screen.getByRole("button", { name: "Create override" }));
    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("shows delete override errors, cancel and pending state", async () => {
    api.deleteQuotaOverride.mockRejectedValueOnce(new Error("delete refused"));
    renderPage();
    await screen.findByText("Quotas & Rate Limits");
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" })[0]);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Delete override?")).not.toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" })[0]);
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" }).pop()!);
    expect(await screen.findByText("delete refused")).toBeInTheDocument();
    api.deleteQuotaOverride.mockReturnValue(new Promise(() => {}));
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" }).pop()!);
    expect(
      await screen.findByRole("button", { name: "Deleting…" }),
    ).toBeDisabled();
  });

  it("falls back to empty lists when overrides and change log fail", async () => {
    api.listQuotaOverrides.mockRejectedValue(new Error("o"));
    api.listQuotaChangeLog.mockRejectedValue(new Error("c"));
    renderPage();
    expect(await screen.findByText("Quotas & Rate Limits")).toBeInTheDocument();
    expect(screen.getByText("No overrides configured.")).toBeInTheDocument();
  });

  it("retries a policy request that fails with a non-404 status", async () => {
    api.getQuotaPolicy.mockRejectedValue({ status: 500 });
    renderPage();
    await waitFor(() => expect(api.getQuotaPolicy).toHaveBeenCalledTimes(2), {
      timeout: 4000,
    });
    expect(await screen.findByText("Quotas & Rate Limits")).toBeInTheDocument();
  }, 15000);
});
