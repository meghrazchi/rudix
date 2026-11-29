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

describe("AdminQuotasPage coverage", () => {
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

  it("blocks non-admin roles without fetching", () => {
    setRole("member");
    renderPage();
    expect(screen.getByText("Quota management restricted")).toBeInTheDocument();
    expect(api.getAdminQuotaUsage).not.toHaveBeenCalled();
  });

  it("shows forbidden state when the usage API returns 403", async () => {
    api.getAdminQuotaUsage.mockRejectedValue({ status: 403 });
    renderPage();
    expect(
      await screen.findByText("Quota management unavailable"),
    ).toBeInTheDocument();
  });

  it("shows an error state with retry on a server failure", async () => {
    api.getAdminQuotaUsage.mockRejectedValueOnce(new Error("boom"));
    renderPage();
    expect(
      await screen.findByText("Unable to load quota data"),
    ).toBeInTheDocument();
    api.getAdminQuotaUsage.mockResolvedValue(DASHBOARD);
    fireEvent.click(screen.getByRole("button", { name: /retry|try again/i }));
    expect(await screen.findByText("Quotas & Rate Limits")).toBeInTheDocument();
  });

  it("renders usage rows with status badges, overage notice and bars", async () => {
    renderPage();
    expect(await screen.findByText("Quotas & Rate Limits")).toBeInTheDocument();
    expect(screen.getByText(/Overage detected/)).toBeInTheDocument();
    expect(screen.getByText("Over limit")).toBeInTheDocument();
    expect(screen.getByText("Soft limit exceeded")).toBeInTheDocument();
    expect(screen.getByText("Near limit")).toBeInTheDocument();
    expect(screen.getAllByText("OK")).toHaveLength(2);
    expect(screen.getByText("No limit")).toBeInTheDocument();
    expect(screen.getByText("100%")).toBeInTheDocument();
    expect(screen.getByText("85%")).toBeInTheDocument();
    expect(screen.getByText("abcdef12…")).toBeInTheDocument();
    expect(screen.getByText("Org-wide")).toBeInTheDocument();
    expect(screen.getByText("Unlimited")).toBeInTheDocument();
    expect(screen.getByText("Never")).toBeInTheDocument();
    expect(screen.getByText("Launch week")).toBeInTheDocument();
    expect(screen.getByText("Raised uploads")).toBeInTheDocument();
    expect(screen.getByText("No note")).toBeInTheDocument();
  });

  it("submits an edited limit with parsed numbers and change note", async () => {
    api.updateQuotaPolicy.mockResolvedValue(POLICY);
    renderPage();
    await screen.findByText("Quotas & Rate Limits");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    expect(screen.getByText("Edit limit — Uploads")).toBeInTheDocument();
    const soft = screen.getByPlaceholderText("No soft limit");
    const hard = screen.getByPlaceholderText("No hard limit");
    expect(soft).toHaveValue(50);
    expect(hard).toHaveValue(100);
    fireEvent.change(soft, { target: { value: "" } });
    fireEvent.change(hard, { target: { value: "250" } });
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "per_hour" },
    });
    fireEvent.change(screen.getByPlaceholderText("Reason for change"), {
      target: { value: "bump" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save limit" }));
    await waitFor(() => expect(api.updateQuotaPolicy).toHaveBeenCalled());
    expect(api.updateQuotaPolicy.mock.calls[0][0]).toEqual({
      uploads: { soft_limit: null, hard_limit: 250, reset_window: "per_hour" },
      change_note: "bump",
    });
    await waitFor(() =>
      expect(
        screen.queryByText("Edit limit — Uploads"),
      ).not.toBeInTheDocument(),
    );
  });

  it("rejects negative limits as null and allows cancel", async () => {
    api.updateQuotaPolicy.mockRejectedValue(new Error("nope"));
    renderPage();
    await screen.findByText("Quotas & Rate Limits");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[1]);
    fireEvent.change(screen.getByPlaceholderText("No hard limit"), {
      target: { value: "-5" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save limit" }));
    await waitFor(() => expect(api.updateQuotaPolicy).toHaveBeenCalled());
    const payload = api.updateQuotaPolicy.mock.calls[0][0];
    expect(payload.questions.hard_limit).toBeNull();
    expect(payload.change_note).toBeNull();
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(screen.queryByText(/Edit limit/)).not.toBeInTheDocument();
  });

  it("resets the policy after confirmation", async () => {
    api.resetQuotaPolicy.mockResolvedValue(undefined);
    renderPage();
    await screen.findByText("Quotas & Rate Limits");
    fireEvent.click(screen.getByRole("button", { name: "Reset to defaults" }));
    expect(screen.getByText("Reset quota policy?")).toBeInTheDocument();
    fireEvent.click(
      screen.getAllByRole("button", { name: "Reset to defaults" })[1],
    );
    await waitFor(() => expect(api.resetQuotaPolicy).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.queryByText("Reset quota policy?")).not.toBeInTheDocument(),
    );
  });

  it("cancels reset confirmation", async () => {
    renderPage();
    await screen.findByText("Quotas & Rate Limits");
    fireEvent.click(screen.getByRole("button", { name: "Reset to defaults" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Reset quota policy?")).not.toBeInTheDocument();
    expect(api.resetQuotaPolicy).not.toHaveBeenCalled();
  });

  it("creates an override only when a reason is given", async () => {
    api.createQuotaOverride.mockResolvedValue({});
    renderPage();
    await screen.findByText("Quotas & Rate Limits");
    fireEvent.click(screen.getByRole("button", { name: "Add override" }));
    const create = screen.getByRole("button", { name: "Create override" });
    expect(create).toBeDisabled();
    fireEvent.change(screen.getAllByRole("combobox")[0], {
      target: { value: "tokens" },
    });
    fireEvent.change(screen.getByPlaceholderText("Unlimited"), {
      target: { value: "900" },
    });
    fireEvent.change(screen.getByPlaceholderText("Required"), {
      target: { value: "Pilot extension" },
    });
    expect(create).toBeEnabled();
    fireEvent.click(create);
    await waitFor(() => expect(api.createQuotaOverride).toHaveBeenCalled());
    expect(api.createQuotaOverride.mock.calls[0][0]).toEqual({
      quota_type: "tokens",
      hard_limit_override: 900,
      reason: "Pilot extension",
      expires_at: null,
    });
  });

  it("cancels the override modal", async () => {
    renderPage();
    await screen.findByText("Quotas & Rate Limits");
    fireEvent.click(screen.getByRole("button", { name: "Add override" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(
      screen.queryByRole("button", { name: "Create override" }),
    ).not.toBeInTheDocument();
  });

  it("deletes an override after confirmation", async () => {
    api.deleteQuotaOverride.mockResolvedValue(undefined);
    renderPage();
    await screen.findByText("Quotas & Rate Limits");
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" })[0]);
    expect(screen.getByText("Delete override?")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" }).pop()!);
    await waitFor(() =>
      expect(api.deleteQuotaOverride).toHaveBeenCalledWith("ov-1"),
    );
  });

  it("hides owner-only controls for admins", async () => {
    setRole("admin");
    renderPage();
    await screen.findByText("Quotas & Rate Limits");
    expect(
      screen.queryByRole("button", { name: "Add override" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Delete" }),
    ).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Edit" }).length).toBe(5);
  });

  it("shows the empty overrides message and hides reset without a policy", async () => {
    api.listQuotaOverrides.mockResolvedValue({ items: [], total: 0 });
    api.getQuotaPolicy.mockRejectedValue({ status: 404 });
    renderPage();
    expect(
      await screen.findByText("No overrides configured."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Reset to defaults" }),
    ).not.toBeInTheDocument();
  });
});
