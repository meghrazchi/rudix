import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminUsagePage } from "@/components/admin/AdminUsagePage";

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));
vi.mock("@/lib/api/admin-usage", () => ({
  getUsageDashboard: () => new Promise(() => {}),
  exportUsageDashboard: vi.fn(),
  getUsageStageCosts: () => new Promise(() => {}),
}));

// Translations whose metricTitles map is empty exercise the per-card fallbacks.
vi.mock("next-intl", async (importOriginal) => {
  const actual = await importOriginal<typeof import("next-intl")>();
  const messages = structuredClone(
    (await import("@/i18n/messages/en.json")).default,
  ) as Record<string, Record<string, unknown>>;
  messages.adminUsage.metricTitles = {};
  return {
    ...actual,
    useTranslations: (namespace: string) =>
      actual.createTranslator({ locale: "en", messages, namespace }),
    useLocale: () => "en",
  };
});

describe("AdminUsagePage metric title fallbacks", () => {
  it("falls back to default labels when metricTitles are missing", () => {
    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={qc}>
        <AdminUsagePage />
      </QueryClientProvider>,
    );
    // Cards backed by a translated fallback keep a readable title.
    expect(screen.getAllByText("Questions").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Est. cost").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Agent runs").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Eval runs").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Latency").length).toBeGreaterThan(0);
  });
});
