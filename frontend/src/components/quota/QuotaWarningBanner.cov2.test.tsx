import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { QuotaWarningBanner } from "@/components/quota/QuotaWarningBanner";
import { queryKeys } from "@/lib/api/query";

const mocks = vi.hoisted(() => ({
  getMyQuotaUsage: vi.fn(),
}));

vi.mock("@/lib/api/quotas", () => ({
  getMyQuotaUsage: mocks.getMyQuotaUsage,
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: { status: "authenticated" } }),
}));

function item(quota_type: string, flags: Record<string, boolean> = {}) {
  return {
    quota_type,
    over_hard_limit: false,
    over_soft_limit: false,
    near_limit: false,
    ...flags,
  };
}

async function renderResolved(items: unknown[]) {
  mocks.getMyQuotaUsage.mockResolvedValue({ quota_usage: items });
  const client = new QueryClient();
  const view = render(
    <QueryClientProvider client={client}>
      <QuotaWarningBanner />
    </QueryClientProvider>,
  );
  await waitFor(() =>
    expect(client.getQueryState(queryKeys.quotas.myUsage)?.status).toBe(
      "success",
    ),
  );
  return view;
}

beforeEach(() => {
  mocks.getMyQuotaUsage.mockReset();
});

describe("QuotaWarningBanner resolved states", () => {
  it("renders nothing once the usage resolved without any limit flag", async () => {
    const { container } = await renderResolved([
      item("seats"),
      item("agent_runs"),
    ]);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(container).toBeEmptyDOMElement();
  });

  it("falls back to the raw name for unknown hard-limit and near-limit types", async () => {
    await renderResolved([item("mystery_hard", { over_hard_limit: true })]);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Hard limit reached for mystery_hard.",
    );
  });

  it("uses raw names for unknown near-limit types", async () => {
    await renderResolved([item("mystery_near", { near_limit: true })]);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Approaching quota limit for mystery_near.",
    );
  });
});
