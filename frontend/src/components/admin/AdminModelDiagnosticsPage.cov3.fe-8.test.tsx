import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminModelDiagnosticsPage } from "@/components/admin/AdminModelDiagnosticsPage";

const api = vi.hoisted(() => ({
  getModelProviderDiagnostics: vi.fn(),
  testModelProviderConnection: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "u1",
        organizationId: "org-1",
        organizationName: "Test Org",
        role: "admin",
        email: "admin@test.com",
      },
    },
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));

vi.mock("@/lib/api/model-provider-diagnostics", () => ({
  getModelProviderDiagnostics: () => api.getModelProviderDiagnostics(),
  testModelProviderConnection: (payload: unknown) =>
    api.testModelProviderConnection(payload),
}));

const rerankerCard = {
  provider_key: "reranker",
  provider_type: "local",
  model_name: "",
  is_configured: true,
  task_assignments: [],
  capability: null,
  reindex_required: false,
};

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdminModelDiagnosticsPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.resetAllMocks();
  api.getModelProviderDiagnostics.mockResolvedValue({
    providers: [rerankerCard],
  });
});

describe("AdminModelDiagnosticsPage remaining paths", () => {
  it("names an unknown provider by its key and dashes a missing model", async () => {
    renderPage();
    expect(await screen.findByText("reranker provider")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("—");
  });

  it("shows a failed connection test as an error result", async () => {
    api.testModelProviderConnection.mockRejectedValue(
      new Error("socket hang up"),
    );
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Test connection" }),
    );
    expect(await screen.findByText("socket hang up")).toBeInTheDocument();
    expect(screen.getByText("Error")).toBeInTheDocument();
    expect(api.testModelProviderConnection).toHaveBeenCalledWith({
      provider_key: "reranker",
    });
    expect(
      screen.getByRole("button", { name: "Test connection" }),
    ).toBeEnabled();
  });

  it("styles an unrecognised test status neutrally", async () => {
    api.testModelProviderConnection.mockResolvedValue({
      provider_key: "reranker",
      status: "degraded",
      latency_ms: null,
      error_message: null,
    });
    renderPage();
    fireEvent.click(
      await screen.findByRole("button", { name: "Test connection" }),
    );
    expect(
      (await screen.findByText("adminModelDiagnostics.statuses.degraded"))
        .className,
    ).toContain("bg-gray-100");
    expect(screen.queryByText(/ ms$/)).toBeNull();
  });

  it("shows the forbidden state with the request id", async () => {
    api.getModelProviderDiagnostics.mockRejectedValue({
      status: 403,
      requestId: "req-diag-1",
    });
    renderPage();
    expect(
      await screen.findByText("Model diagnostics unavailable"),
    ).toBeInTheDocument();
    expect(screen.getByText("req-diag-1")).toBeInTheDocument();
  });

  it("retries a failed load", async () => {
    api.getModelProviderDiagnostics.mockRejectedValueOnce(new Error("boom"));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByText("reranker provider")).toBeInTheDocument();
    expect(api.getModelProviderDiagnostics).toHaveBeenCalledTimes(2);
  });

  it("shows the empty state when the payload is null", async () => {
    api.getModelProviderDiagnostics.mockResolvedValue(null);
    renderPage();
    expect(
      await screen.findByText("No provider configuration found."),
    ).toBeInTheDocument();
  });
});
