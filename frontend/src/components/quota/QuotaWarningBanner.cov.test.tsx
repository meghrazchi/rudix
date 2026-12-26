import { beforeEach, describe, expect, it, vi } from "vitest";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";

import { QuotaWarningBanner } from "@/components/quota/QuotaWarningBanner";

const mocks = vi.hoisted(() => ({
  getMyQuotaUsage: vi.fn(),
  auth: { status: "authenticated" as string },
}));

vi.mock("@/lib/api/quotas", () => ({
  getMyQuotaUsage: mocks.getMyQuotaUsage,
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: mocks.auth }),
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

function renderBanner(
  props: { filterTypes?: never[]; className?: string } = {},
) {
  const client = new QueryClient();
  return render(
    <QueryClientProvider client={client}>
      <QuotaWarningBanner {...props} />
    </QueryClientProvider>,
  );
}

function usage(items: unknown[]) {
  mocks.getMyQuotaUsage.mockResolvedValue({ quota_usage: items });
}

describe("QuotaWarningBanner", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mocks.auth.status = "authenticated";
  });

  it("shows a blocking error for hard limits with friendly names", async () => {
    usage([
      item("uploads", { over_hard_limit: true, over_soft_limit: true }),
      item("storage_bytes", { over_hard_limit: true }),
      item("tokens", { near_limit: true }),
    ]);
    renderBanner({ className: "extra-class" });
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(
      "Hard limit reached for uploads, storage. Further actions are blocked until the limit resets.",
    );
    expect(alert).toHaveClass("bg-app-danger-soft", "extra-class");
  });

  it("shows a soft-limit warning, using the raw name for unknown types", async () => {
    usage([
      item("questions", { over_soft_limit: true }),
      item("custom_quota", { over_soft_limit: true }),
    ]);
    renderBanner();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(
      "Soft limit exceeded for chat questions, custom_quota. Contact your admin to increase limits.",
    );
    expect(alert).toHaveClass("bg-app-warning-soft");
  });

  it("shows an approaching-limit warning", async () => {
    usage([item("api_calls", { near_limit: true }), item("seats")]);
    renderBanner();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Approaching quota limit for API calls.",
    );
  });

  it("renders nothing when no limits are near", async () => {
    usage([item("seats"), item("agent_runs")]);
    const { container } = renderBanner();
    await waitFor(() => expect(mocks.getMyQuotaUsage).toHaveBeenCalled());
    expect(screen.queryByRole("alert")).toBeNull();
    expect(container).toBeEmptyDOMElement();
  });

  it("restricts the banner to filtered quota types", async () => {
    usage([
      item("uploads", { over_hard_limit: true }),
      item("connectors", { near_limit: true }),
    ]);
    renderBanner({ filterTypes: ["connectors"] as never[] });
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Approaching quota limit for connectors.",
    );
  });

  it("does not fetch or render when unauthenticated", async () => {
    mocks.auth.status = "unauthenticated";
    usage([item("uploads", { over_hard_limit: true })]);
    const { container } = renderBanner();
    expect(container).toBeEmptyDOMElement();
    expect(mocks.getMyQuotaUsage).not.toHaveBeenCalled();
  });
});
