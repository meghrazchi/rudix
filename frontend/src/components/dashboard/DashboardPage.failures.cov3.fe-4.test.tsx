import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DashboardPage } from "@/components/dashboard/DashboardPage";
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

function callsWithLimit(limit: number): number {
  return mockApi.listDocuments.mock.calls.filter(
    ([options]) => (options as ListDocumentsOptions)?.limit === limit,
  ).length;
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

function kpiCard(title: string): HTMLElement {
  const card = screen.getByText(title).closest("article");
  if (!card) {
    throw new Error(`KPI card "${title}" was not found`);
  }
  return card;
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

describe("DashboardPage pagination and summaries", () => {
  it("returns to the first page of latest documents", async () => {
    const user = userEvent.setup();
    mockApi.listDocuments.mockImplementation(
      (options: ListDocumentsOptions) => {
        const offset = options.offset ?? 0;
        if (options.limit === 5) {
          return Promise.resolve(
            page([documentRow(`at-${offset}`, "indexed")], 6),
          );
        }
        return Promise.resolve(page([]));
      },
    );
    renderPage();
    const section = within(articleFor("Latest documents"));
    await section.findByText("at-0.pdf");

    await user.click(section.getByRole("button", { name: /Next/ }));
    await section.findByText("at-5.pdf");
    await user.click(section.getByRole("button", { name: /Previous/ }));

    expect(await section.findByText("at-0.pdf")).toBeInTheDocument();
    expect(section.getByText("Page 1 of 2")).toBeInTheDocument();
  });

  it("ignores an invalid row cap and a missing indexed total", async () => {
    process.env.NEXT_PUBLIC_DASHBOARD_MAX_DOCUMENT_ROWS = "-5";
    mockApi.listDocuments.mockImplementation(
      (options: ListDocumentsOptions) => {
        if (options.status === "indexed") {
          return Promise.resolve({ items: [], limit: 1, offset: 0 });
        }
        return Promise.resolve(page([documentRow("only", "indexed")]));
      },
    );
    renderPage();

    await waitFor(() =>
      expect(
        within(kpiCard("Indexed documents")).getByText("0"),
      ).toBeInTheDocument(),
    );
    expect(
      within(kpiCard("Total documents")).getByText("1"),
    ).toBeInTheDocument();
    expect(callsWithLimit(200)).toBe(1);
  });

  it("shows no token share without token counts", async () => {
    renderPage();

    expect(await screen.findByText("Input token share")).toBeInTheDocument();
    await screen.findByText("Series points");
    expect(
      screen.getByText("Input token share").nextElementSibling,
    ).toHaveTextContent("N/A");
  });

  it("requests the newly selected usage range", async () => {
    const user = userEvent.setup();
    renderPage();
    await waitFor(() =>
      expect(mockApi.getUsageSummary).toHaveBeenCalledTimes(1),
    );

    await user.selectOptions(screen.getByRole("combobox"), "7d");

    await waitFor(() =>
      expect(mockApi.getUsageSummary).toHaveBeenCalledTimes(2),
    );
    const [first] = mockApi.getUsageSummary.mock.calls[0] as [
      { from: string; to: string },
    ];
    const [second] = mockApi.getUsageSummary.mock.calls[1] as [
      { from: string; to: string },
    ];
    expect(second.to).toBe(first.to);
    expect(second.from > first.from).toBe(true);
  });
});

describe("DashboardPage failures", () => {
  it("retries each failed KPI query", async () => {
    const user = userEvent.setup();
    mockApi.listDocuments.mockRejectedValue(new Error("Documents down"));
    mockApi.getChatStats.mockRejectedValue(new Error("Stats down"));
    renderPage();

    await waitFor(() =>
      expect(
        within(kpiCard("Questions asked")).getByText("Stats down"),
      ).toBeInTheDocument(),
    );
    for (const title of ["Indexed documents", "Total chunks"]) {
      const before = callsWithLimit(200);
      const retry = await within(kpiCard(title)).findByRole("button", {
        name: "Retry",
      });
      await user.click(retry);
      await waitFor(() => expect(callsWithLimit(200)).toBe(before + 1));
    }

    await user.click(
      await within(kpiCard("Questions asked")).findByRole("button", {
        name: "Retry",
      }),
    );
    await waitFor(() => expect(mockApi.getChatStats).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("Degraded")).toBeInTheDocument();
  });

  it("retries the usage, activity and latest document panels", async () => {
    const user = userEvent.setup();
    mockApi.getUsageSummary.mockRejectedValue(new Error("Usage down"));
    mockApi.listDocuments.mockImplementation(
      (options: ListDocumentsOptions) => {
        if (options.limit === 50) {
          return Promise.reject(new Error("Activity down"));
        }
        if (options.limit === 5) {
          return Promise.reject(new Error("Latest down"));
        }
        return Promise.resolve(page([]));
      },
    );
    renderPage();

    const retryIn = async (message: string) => {
      const alert = (await screen.findByText(message)).closest("section");
      if (!alert) {
        throw new Error(`Error "${message}" was not found`);
      }
      await user.click(within(alert).getByRole("button", { name: "Retry" }));
    };

    await retryIn("Usage down");
    await waitFor(() =>
      expect(mockApi.getUsageSummary).toHaveBeenCalledTimes(2),
    );

    await retryIn("Latest down");
    await waitFor(() => expect(callsWithLimit(5)).toBe(2));

    await retryIn("Activity down");
    await waitFor(() => expect(callsWithLimit(50)).toBe(2));
    expect(mockApi.listChatSessions).toHaveBeenCalledTimes(2);
    expect(mockApi.listAuditLogs).toHaveBeenCalledTimes(2);
  });

  it("does not refetch audit logs on retry for non-admins", async () => {
    const user = userEvent.setup();
    signInAs("member");
    mockApi.listChatSessions.mockRejectedValue(new Error("Sessions down"));
    renderPage();

    await screen.findByText("Sessions down");
    await user.click(
      within(articleFor("Recent activity")).getByRole("button", {
        name: "Retry",
      }),
    );

    await waitFor(() =>
      expect(mockApi.listChatSessions).toHaveBeenCalledTimes(2),
    );
    expect(mockApi.listAuditLogs).not.toHaveBeenCalled();
  });

  it("explains why audit activity is unavailable", async () => {
    mockApi.listAuditLogs.mockRejectedValue(new Error("Audit log offline"));
    renderPage();

    const section = within(articleFor("Recent activity"));
    expect(await section.findByText("Audit log offline")).toBeInTheDocument();
    expect(
      section.getByText("No recent activity available yet."),
    ).toBeInTheDocument();
  });
});
