import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getBillingPlanInfo: vi.fn(),
  planEnabled: true,
  role: "owner" as string | null,
}));

vi.mock("@/lib/api/billing", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/billing")>()),
  getBillingCapabilities: () => ({
    planEnabled: mocks.planEnabled,
    usageEnabled: false,
    quotasEnabled: false,
    invoicesEnabled: false,
    billingContactEnabled: false,
    updateBillingContactEnabled: false,
    portalSessionEnabled: false,
  }),
  getBillingPlanInfo: () => mocks.getBillingPlanInfo(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: mocks.role ? { role: mocks.role } : null,
    },
  }),
}));
vi.mock("@/components/settings/billing/PaymentsSection", () => ({
  PaymentsSection: () => <div data-testid="payments" />,
}));
vi.mock("@/components/settings/billing/UsageSummarySection", () => ({
  UsageSummarySection: () => <div data-testid="usage" />,
}));
vi.mock("@/components/settings/billing/QuotaSection", () => ({
  QuotaSection: () => <div data-testid="quota" />,
}));
vi.mock("@/components/settings/billing/InvoiceSection", () => ({
  InvoiceSection: () => <div data-testid="invoices" />,
}));
vi.mock("@/components/settings/billing/BillingPlanCard", () => ({
  PlanCard: ({ plan }: { plan: { plan_name: string } }) => (
    <div data-testid="plan-card">{plan.plan_name}</div>
  ),
}));
vi.mock("@/components/settings/billing/BillingContactSection", () => ({
  BillingContactSection: () => <div data-testid="contact" />,
  BillingNotificationsInfo: () => <div data-testid="notifications-info" />,
  BillingPortalFallback: ({ portalUrl }: { portalUrl: string | null }) => (
    <div data-testid="portal-fallback">{portalUrl ?? "none"}</div>
  ),
}));

import { BillingSettingsTab } from "@/components/settings/BillingSettingsTab";
import { BillingEndpointUnavailableError } from "@/lib/api/billing";
import { normalizeApiError } from "@/lib/api/errors";
import { renderWithProviders } from "@/test/render";

const PORTAL = "NEXT_PUBLIC_SETTINGS_BILLING_URL";
const originalPortal = process.env[PORTAL];

beforeEach(() => {
  mocks.getBillingPlanInfo.mockReset();
  mocks.planEnabled = true;
  mocks.role = "owner";
  if (originalPortal === undefined) delete process.env[PORTAL];
  else process.env[PORTAL] = originalPortal;
});

describe("BillingSettingsTab plan states", () => {
  it("shows a forbidden state to roles without billing access", () => {
    mocks.role = "viewer";
    renderWithProviders(<BillingSettingsTab />);
    expect(screen.queryByTestId("plan-card")).toBeNull();
    expect(mocks.getBillingPlanInfo).not.toHaveBeenCalled();
    expect(screen.queryByTestId("payments")).toBeNull();
  });

  it("shows a forbidden state without a session", () => {
    mocks.role = null;
    renderWithProviders(<BillingSettingsTab />);
    expect(screen.queryByTestId("payments")).toBeNull();
  });

  it("shows a loading state and then the plan card", async () => {
    mocks.getBillingPlanInfo.mockResolvedValue({ plan_name: "Enterprise" });
    renderWithProviders(<BillingSettingsTab />);
    expect(screen.getByText(/loading/i)).toBeInTheDocument();
    expect(await screen.findByTestId("plan-card")).toHaveTextContent(
      "Enterprise",
    );
    expect(screen.getByTestId("payments")).toBeInTheDocument();
    expect(screen.getByTestId("usage")).toBeInTheDocument();
    expect(screen.getByTestId("invoices")).toBeInTheDocument();
  });

  it("renders nothing for the plan when the API returns no plan", async () => {
    mocks.getBillingPlanInfo.mockResolvedValue(null);
    renderWithProviders(<BillingSettingsTab />);
    await waitFor(() => expect(mocks.getBillingPlanInfo).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.queryByText(/loading/i)).not.toBeInTheDocument(),
    );
    expect(screen.queryByTestId("plan-card")).toBeNull();
    expect(screen.getByTestId("contact")).toBeInTheDocument();
  });

  it("offers a retry for rate limited plan requests", async () => {
    mocks.getBillingPlanInfo.mockRejectedValueOnce(
      normalizeApiError({ status: 429, payload: {} }),
    );
    mocks.getBillingPlanInfo.mockResolvedValue({ plan_name: "Pro" });
    renderWithProviders(<BillingSettingsTab />);
    const retry = await screen.findByRole("button", { name: /retry/i });
    fireEvent.click(retry);
    expect(await screen.findByTestId("plan-card")).toHaveTextContent("Pro");
  });

  it("shows the portal fallback when the billing endpoint is not configured", async () => {
    process.env[PORTAL] = "https://billing.example.com/portal";
    mocks.getBillingPlanInfo.mockRejectedValue(
      new BillingEndpointUnavailableError("planEnabled"),
    );
    renderWithProviders(<BillingSettingsTab />);
    expect(await screen.findByTestId("portal-fallback")).toHaveTextContent(
      "https://billing.example.com/portal",
    );
  });

  it("shows an error state with retry for other failures", async () => {
    mocks.getBillingPlanInfo.mockRejectedValueOnce(
      normalizeApiError({ status: 500, payload: {} }),
    );
    mocks.getBillingPlanInfo.mockResolvedValue({ plan_name: "Pro" });
    renderWithProviders(<BillingSettingsTab />);
    fireEvent.click(await screen.findByRole("button", { name: /retry/i }));
    expect(await screen.findByTestId("plan-card")).toBeInTheDocument();
  });

  it("shows the unavailable note without a portal link when plans are disabled", () => {
    mocks.planEnabled = false;
    renderWithProviders(<BillingSettingsTab />);
    expect(screen.getByText(/not available|unavailable/i)).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
    expect(mocks.getBillingPlanInfo).not.toHaveBeenCalled();
  });

  it("links to the billing portal when plans are disabled but a portal is configured", () => {
    mocks.planEnabled = false;
    process.env[PORTAL] = "https://billing.example.com/portal";
    renderWithProviders(<BillingSettingsTab />);
    expect(screen.getByRole("link")).toHaveAttribute(
      "href",
      "https://billing.example.com/portal",
    );
  });
});
