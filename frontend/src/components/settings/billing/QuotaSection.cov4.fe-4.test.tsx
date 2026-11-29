import { onlineManager } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QuotaSection } from "@/components/settings/billing/QuotaSection";
import { getBillingQuotas } from "@/lib/api/billing";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/billing", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/billing")>()),
  getBillingQuotas: vi.fn(),
}));

afterEach(() => {
  onlineManager.setOnline(true);
});

describe("QuotaSection while offline", () => {
  it("shows the no-data note instead of crashing on a paused query", () => {
    onlineManager.setOnline(false);

    renderWithProviders(
      <QuotaSection
        capabilities={{
          planEnabled: true,
          usageEnabled: true,
          quotasEnabled: true,
          invoicesEnabled: true,
          billingContactEnabled: true,
          updateBillingContactEnabled: true,
          portalSessionEnabled: true,
        }}
      />,
    );

    expect(screen.getByText("No quota data available.")).toBeInTheDocument();
    expect(getBillingQuotas).not.toHaveBeenCalled();
  });
});
