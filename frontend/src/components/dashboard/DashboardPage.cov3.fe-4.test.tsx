import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DashboardPage } from "@/components/dashboard/DashboardPage";
import type { BillingPlanInfo, BillingPlanStatus } from "@/lib/api/billing";
import type { ListDocumentsOptions } from "@/lib/api/documents";
import type { AppRole, SessionState } from "@/lib/auth-session";

const mockState = vi.hoisted(() => ({
  authState: { status: "unauthenticated", session: null } as SessionState,
}));

const mockApi = vi.hoisted(() => ({
  listDocuments: vi.fn(),
  listChatSessions: vi.fn(),
  getChatStats: vi.fn(),
  getUsageSummary: vi.fn(),
  listAuditLogs: vi.fn(),
  getBillingCapabilities: vi.fn(),
  getBillingPlanInfo: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mockState.authState,
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));

vi.mock("@/lib/api/documents", () => ({
  listDocuments: (options?: ListDocumentsOptions) =>
    mockApi.listDocuments(options),
}));

vi.mock("@/lib/api/chat", () => ({
  listChatSessions: (options?: unknown) => mockApi.listChatSessions(options),
  getChatStats: () => mockApi.getChatStats(),
}));

vi.mock("@/lib/api/admin-usage", () => ({
  getUsageSummary: (options?: unknown) => mockApi.getUsageSummary(options),
  listAuditLogs: (options?: unknown) => mockApi.listAuditLogs(options),
}));

vi.mock("@/lib/api/billing", () => ({
  getBillingCapabilities: () => mockApi.getBillingCapabilities(),
  getBillingPlanInfo: (...args: unknown[]) =>
    mockApi.getBillingPlanInfo(...args),
}));

function signInAs(role: AppRole) {
  mockState.authState = {
    status: "authenticated",
    session: {
      userId: "u-1",
      email: "user@example.com",
      role,
      organizationId: "org-1",
      organizationName: "Org One",
      accessToken: "token-1",
    },
  };
}

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <DashboardPage />
    </QueryClientProvider>,
  );
  return queryClient;
}

function documentRow(
  id: string,
  status: string,
  overrides: Record<string, unknown> = {},
) {
  return {
    document_id: id,
    filename: `${id}.pdf`,
    file_type: "pdf",
    status,
    chunk_count: 3,
    error_message: null,
    created_at: "2026-05-01T12:00:00Z",
    updated_at: "2026-05-01T12:00:00Z",
    ...overrides,
  };
}

function auditRow(
  id: string,
  action: string,
  resourceType: string,
  resourceId: string | null,
  createdAt: string,
) {
  return {
    audit_log_id: id,
    organization_id: "org-1",
    user_id: "u-1",
    action,
    resource_type: resourceType,
    resource_id: resourceId,
    request_id: null,
    metadata: {},
    created_at: createdAt,
  };
}

function planInfo(
  status: BillingPlanStatus,
  trialEndDate: string | null = null,
): BillingPlanInfo {
  return {
    plan_name: "Team",
    status,
    billing_cycle: "monthly",
    renewal_date: null,
    trial_end_date: trialEndDate,
    seats_used: 1,
    seats_included: 5,
    storage_used_gb: 1,
    storage_included_gb: 10,
    monthly_questions_used: 0,
    monthly_questions_included: 100,
    token_allowance_used: 0,
    token_allowance_included: 100,
    evaluation_allowance_used: null,
    evaluation_allowance_included: null,
    agent_allowance_used: null,
    agent_allowance_included: null,
    connector_allowance_used: null,
    connector_allowance_included: null,
    can_manage_subscription: true,
    can_cancel_plan: true,
  };
}

function usageSummary(totals: Record<string, unknown> = {}) {
  return {
    organization_id: "org-1",
    range: { from: "2026-05-01", to: "2026-05-14" },
    granularity: "day",
    totals,
    series: [],
  };
}

function page(items: unknown[], total: number | undefined = items.length) {
  return { items, total, limit: 50, offset: 0 };
}

function articleFor(heading: string): HTMLElement {
  const article = screen
    .getByRole("heading", { name: heading })
    .closest("article");
  if (!article) {
    throw new Error(`Section "${heading}" was not found`);
  }
  return article;
}

const originalEnv = { ...process.env };

beforeEach(() => {
  process.env = {
    ...originalEnv,
    NEXT_PUBLIC_DASHBOARD_ENABLE_ADMIN_USAGE: "yes",
  };
  vi.resetAllMocks();
  signInAs("admin");
  mockApi.listDocuments.mockResolvedValue(page([]));
  mockApi.listChatSessions.mockResolvedValue(page([]));
  mockApi.getChatStats.mockResolvedValue({
    questions_asked: 0,
    total_sessions: 0,
  });
  mockApi.getUsageSummary.mockResolvedValue(usageSummary());
  mockApi.listAuditLogs.mockResolvedValue(page([]));
  mockApi.getBillingCapabilities.mockReturnValue({ planEnabled: false });
});

afterEach(() => {
  process.env = originalEnv;
});

describe("DashboardPage billing banner", () => {
  beforeEach(() => {
    signInAs("billing_admin");
    mockApi.getBillingCapabilities.mockReturnValue({ planEnabled: true });
  });

  it.each<[BillingPlanStatus, string]>([
    ["cancelled", "Subscription cancelled"],
    ["free", "Free plan"],
    ["self_hosted", "Self-hosted deployment"],
    ["unknown", "Billing state unknown"],
  ])("describes a %s plan", async (status, title) => {
    mockApi.getBillingPlanInfo.mockResolvedValue(planInfo(status));
    renderPage();

    expect(await screen.findByText(title)).toBeInTheDocument();
  });

  it("names the trial end date when one is known", async () => {
    const end = "2026-06-15T12:00:00Z";
    mockApi.getBillingPlanInfo.mockResolvedValue(planInfo("trialing", end));
    renderPage();

    expect(
      await screen.findByText(
        `Your trial ends on ${new Date(end).toLocaleDateString()}.`,
      ),
    ).toBeInTheDocument();
  });

  it("uses the generic trial copy without an end date", async () => {
    mockApi.getBillingPlanInfo.mockResolvedValue(planInfo("trialing"));
    renderPage();

    expect(
      await screen.findByText("Your workspace is currently in a trial period."),
    ).toBeInTheDocument();
  });

  it("stays hidden for an active plan", async () => {
    mockApi.getBillingPlanInfo.mockResolvedValue(planInfo("active"));
    const queryClient = renderPage();

    await waitFor(() =>
      expect(
        queryClient.getQueryData(["billing", "dashboard", "plan"]),
      ).toBeDefined(),
    );
    expect(
      screen.queryByRole("link", { name: "Open billing" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("Billing is active")).not.toBeInTheDocument();
  });
});

describe("DashboardPage activity and latest documents", () => {
  beforeEach(() => {
    const activityDocs = [
      documentRow("queued", "uploaded", {
        updated_at: "2026-05-20T12:00:00Z",
      }),
      documentRow("broken", "failed", {
        error_message: "Parser crashed",
        updated_at: "2026-05-19T12:00:00Z",
      }),
      documentRow("leaving", "deleting", {
        updated_at: "2026-05-18T12:00:00Z",
      }),
    ];
    const latest = [
      documentRow("queued", "uploaded", { file_type: "docx" }),
      documentRow("broken", "failed"),
      documentRow("leaving", "deleting"),
      documentRow("held", "quarantined"),
    ];
    mockApi.listDocuments.mockImplementation(
      (options: ListDocumentsOptions) => {
        if (options.limit === 50) {
          return Promise.resolve(page(activityDocs));
        }
        if (options.limit === 5) {
          // no total in the payload
          return Promise.resolve({ items: latest, limit: 5, offset: 0 });
        }
        return Promise.resolve({ items: [], limit: 200, offset: 0 });
      },
    );
    mockApi.listChatSessions.mockResolvedValue(
      page([
        {
          session_id: "s-1",
          title: null,
          message_count: 2,
          updated_at: "2026-05-17T12:00:00Z",
        },
        {
          session_id: "s-empty",
          title: "Never used",
          message_count: 0,
          updated_at: "2026-05-21T12:00:00Z",
        },
      ]),
    );
    mockApi.listAuditLogs.mockResolvedValue(
      page([
        auditRow(
          "a-1",
          "evaluation.run.completed",
          "evaluation_run",
          "r-1",
          "2026-05-16T12:00:00Z",
        ),
        auditRow(
          "a-2",
          "pipeline.sync.failed",
          "pipeline_run",
          null,
          "2026-05-15T12:00:00Z",
        ),
        auditRow(
          "a-3",
          "member.invited",
          "membership",
          "m-1",
          "2026-05-14T12:00:00Z",
        ),
        auditRow(
          "a-4",
          "document.read.error",
          "Document",
          "d 9",
          "2026-05-13T12:00:00Z",
        ),
        auditRow(
          "a-5",
          "chat.session.renamed",
          "chat_session",
          "s 9",
          "not-a-date",
        ),
      ]),
    );
  });

  it("categorises, links and paginates the activity timeline", async () => {
    const user = userEvent.setup();
    renderPage();

    const section = within(articleFor("Recent activity"));
    const row = (text: string) => {
      const item = section.getByText(text).closest("li");
      if (!item) {
        throw new Error(`Activity "${text}" was not found`);
      }
      return item;
    };

    await section.findByText("Page 1 of 2");
    expect(row("Document uploaded")).toHaveTextContent("upload_file");
    expect(row("Document failed")).toHaveTextContent(
      "broken.pdf — Parser crashed",
    );
    expect(row("Document updated")).toHaveTextContent("description");
    expect(row("Chat questions")).toHaveTextContent("in Untitled session");
    expect(section.queryByText(/Never used/)).not.toBeInTheDocument();
    expect(row("evaluation.run.completed")).toHaveTextContent("fact_check");
    expect(
      within(row("evaluation.run.completed")).getByRole("link"),
    ).toHaveAttribute("href", "/evaluations");
    expect(section.getByRole("button", { name: /Previous/ })).toBeDisabled();

    await user.click(section.getByRole("button", { name: /Next/ }));

    expect(section.getByText("Showing 6-9 of 9 events.")).toBeInTheDocument();
    expect(row("pipeline.sync.failed")).toHaveTextContent("error");
    expect(
      within(row("pipeline.sync.failed")).getByRole("link"),
    ).toHaveAttribute("href", "/rag-pipeline");
    expect(
      within(row("pipeline.sync.failed")).getByText("pipeline_run"),
    ).toBeInTheDocument();
    expect(row("member.invited")).toHaveTextContent("admin_panel_settings");
    expect(
      within(row("member.invited")).queryByRole("link"),
    ).not.toBeInTheDocument();
    expect(
      within(row("document.read.error")).getByRole("link"),
    ).toHaveAttribute("href", "/documents?document_id=d%209");
    expect(
      within(row("chat.session.renamed")).getByRole("link"),
    ).toHaveAttribute("href", "/chat?session_id=s%209");
    expect(
      within(row("chat.session.renamed")).getByText("not-a-date"),
    ).toBeInTheDocument();

    await user.click(section.getByRole("button", { name: /Previous/ }));
    expect(section.getByText("Page 1 of 2")).toBeInTheDocument();
    expect(section.getByText("Document uploaded")).toBeInTheDocument();
  });

  it("badges each status and copes with a missing total", async () => {
    renderPage();
    const section = within(articleFor("Latest documents"));

    expect(await section.findByText("uploaded")).toHaveClass("bg-amber-100");
    expect(section.getByText("failed")).toHaveClass("bg-rose-100");
    expect(section.getByText("deleting")).toHaveClass("bg-slate-200");
    expect(section.getByText("quarantined")).toHaveClass("bg-slate-100");
    expect(
      section.getByText("queued.pdf").previousElementSibling,
    ).toHaveTextContent("description");
    expect(
      section.getByText("broken.pdf").previousElementSibling,
    ).toHaveTextContent("picture_as_pdf");
    expect(
      section.getByRole("link", { name: "Manage all 0 documents" }),
    ).toHaveAttribute("href", "/documents");
    expect(
      section.queryByRole("button", { name: /Next/ }),
    ).not.toBeInTheDocument();
  });
});
