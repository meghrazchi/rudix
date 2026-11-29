import {
  onlineManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DashboardPage } from "@/components/dashboard/DashboardPage";
import type { ListDocumentsOptions } from "@/lib/api/documents";
import type { SessionState } from "@/lib/auth-session";

const mockState = vi.hoisted(() => ({
  authState: { status: "unauthenticated", session: null } as SessionState,
}));

const mockApi = vi.hoisted(() => ({
  listDocuments: vi.fn(),
  listChatSessions: vi.fn(),
  getChatStats: vi.fn(),
  getUsageSummary: vi.fn(),
  listAuditLogs: vi.fn(),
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
  getBillingCapabilities: () => ({ planEnabled: false }),
  getBillingPlanInfo: vi.fn(),
}));

function documentRow(id: string, status: string, chunks = 3) {
  return {
    document_id: id,
    filename: `${id}.pdf`,
    file_type: "pdf",
    status,
    chunk_count: chunks,
    error_message: null,
    created_at: "2026-05-01T12:00:00Z",
    updated_at: "2026-05-01T12:00:00Z",
  };
}

function page(items: unknown[], total = items.length) {
  return { items, total, limit: 50, offset: 0 };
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
}

const originalEnv = { ...process.env };

beforeEach(() => {
  process.env = {
    ...originalEnv,
    NEXT_PUBLIC_DASHBOARD_ENABLE_ADMIN_USAGE: "yes",
  };
  vi.resetAllMocks();
  mockState.authState = {
    status: "authenticated",
    session: {
      userId: "u-1",
      email: "user@example.com",
      role: "admin",
      organizationId: "org-1",
      organizationName: "Org One",
      accessToken: "token-1",
    },
  };
  mockApi.listDocuments.mockResolvedValue(page([]));
  mockApi.listChatSessions.mockResolvedValue(page([]));
  mockApi.getChatStats.mockResolvedValue({
    questions_asked: 0,
    total_sessions: 0,
  });
  mockApi.getUsageSummary.mockResolvedValue({
    organization_id: "org-1",
    range: { from: "2026-05-01", to: "2026-05-14" },
    granularity: "day",
    totals: {},
    series: [],
  });
  mockApi.listAuditLogs.mockResolvedValue(page([]));
});

afterEach(() => {
  process.env = originalEnv;
  onlineManager.setOnline(true);
});

describe("DashboardPage data edges", () => {
  it("adds up chunks across several summary pages", async () => {
    mockApi.listDocuments.mockImplementation(
      (options: ListDocumentsOptions) => {
        if (options.limit === 200) {
          const row =
            options.offset === 0
              ? documentRow("first", "indexed", 3)
              : documentRow("second", "indexed", 4);
          return Promise.resolve(page([row], 2));
        }
        return Promise.resolve(page([]));
      },
    );
    renderPage();

    const card = screen.getByText("Total chunks").closest("article");
    expect(card).not.toBeNull();
    expect(
      await within(card as HTMLElement).findByText("7"),
    ).toBeInTheDocument();
    expect(mockApi.listDocuments).toHaveBeenCalledWith(
      expect.objectContaining({ limit: 200, offset: 1 }),
    );
  });

  it("describes a failed document without an error by its name only", async () => {
    mockApi.listDocuments.mockImplementation((options: ListDocumentsOptions) =>
      Promise.resolve(
        options.limit === 50
          ? page([documentRow("silent", "failed")])
          : page([]),
      ),
    );
    renderPage();

    expect(await screen.findByText("Document failed")).toBeInTheDocument();
    expect(screen.getByText("silent.pdf")).toHaveTextContent(/^silent\.pdf$/);
  });

  it("offers the empty state while offline without calling the API", () => {
    onlineManager.setOnline(false);
    renderPage();

    expect(screen.getByText("No activity yet")).toBeInTheDocument();
    expect(mockApi.listDocuments).not.toHaveBeenCalled();
    expect(mockApi.getChatStats).not.toHaveBeenCalled();
  });

  it("survives an empty usage body from the server", async () => {
    mockApi.getUsageSummary.mockResolvedValue(null);
    renderPage();

    await waitFor(() =>
      expect(screen.getByText("Series points").parentElement).toHaveTextContent(
        "Series points0",
      ),
    );
    expect(screen.getByText("Input tokens").parentElement).toHaveTextContent(
      "N/A",
    );
  });
});
