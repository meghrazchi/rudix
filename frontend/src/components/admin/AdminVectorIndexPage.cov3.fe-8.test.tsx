import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminVectorIndexPage } from "@/components/admin/AdminVectorIndexPage";

const getVectorIndexStatus = vi.hoisted(() => vi.fn());

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "user-1",
        email: "user@example.com",
        role: "admin",
        organizationId: "org-1",
        organizationName: "Org One",
      },
    },
  }),
}));
vi.mock("@/lib/api/vector-index", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/vector-index")>()),
  getVectorIndexStatus,
}));

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdminVectorIndexPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  getVectorIndexStatus.mockReset();
});

describe("AdminVectorIndexPage incomplete status", () => {
  it("omits unparsable dates and counts missing progress as zero", async () => {
    getVectorIndexStatus.mockResolvedValue({
      alias: "rudix_live",
      legacy_mode: false,
      active: {
        generation: 1,
        embedding_model: "model-a",
        vector_size: 768,
        activated_at: "not-a-date",
      },
      building: {
        generation: 2,
        embedding_model: "model-b",
        state: "verifying",
        started_at: "not-a-date",
      },
      progress: null,
    });
    renderPage();
    expect(await screen.findByText("model-b")).toBeInTheDocument();
    expect(screen.getByText("0 of 0 (0%)")).toBeInTheDocument();
    expect(screen.queryByText("Active since")).toBeNull();
    expect(screen.queryByText("Started")).toBeNull();
    expect(screen.queryByText("not-a-date")).toBeNull();
  });

  it("shows the empty state when no status is returned", async () => {
    getVectorIndexStatus.mockResolvedValue(null);
    renderPage();
    expect(await screen.findByText("No status available")).toBeInTheDocument();
  });
});
