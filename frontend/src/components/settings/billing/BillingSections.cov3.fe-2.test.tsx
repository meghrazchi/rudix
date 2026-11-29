import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  BillingContactSection,
  BillingNotificationsInfo,
  BillingPortalFallback,
} from "@/components/settings/billing/BillingContactSection";
import { PlanCard } from "@/components/settings/billing/BillingPlanCard";
import {
  formatDate,
  formatNumber,
  formatStorageGb,
} from "@/components/settings/billing/billingShared";
import { InvoiceSection } from "@/components/settings/billing/InvoiceSection";
import { QuotaSection } from "@/components/settings/billing/QuotaSection";
import { UsageSummarySection } from "@/components/settings/billing/UsageSummarySection";
import type {
  BillingCapabilities,
  BillingContact,
  BillingPlanInfo,
  BillingUsageSummary,
} from "@/lib/api/billing";
import { normalizeApiError } from "@/lib/api/errors";
import { createTestQueryClient, renderWithProviders } from "@/test/render";

const mockApi = vi.hoisted(() => ({
  getBillingUsageSummary: vi.fn(),
  getBillingQuotas: vi.fn(),
  getInvoices: vi.fn(),
  getBillingContact: vi.fn(),
}));

vi.mock("@/lib/api/billing", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/billing")>()),
  getBillingUsageSummary: (...a: unknown[]) =>
    mockApi.getBillingUsageSummary(...a),
  getBillingQuotas: () => mockApi.getBillingQuotas(),
  getInvoices: () => mockApi.getInvoices(),
  getBillingContact: () => mockApi.getBillingContact(),
}));

const ENABLED: BillingCapabilities = {
  planEnabled: true,
  usageEnabled: true,
  quotasEnabled: true,
  invoicesEnabled: true,
  billingContactEnabled: true,
  updateBillingContactEnabled: true,
  portalSessionEnabled: true,
};

const DISABLED: BillingCapabilities = {
  planEnabled: false,
  usageEnabled: false,
  quotasEnabled: false,
  invoicesEnabled: false,
  billingContactEnabled: false,
  updateBillingContactEnabled: false,
  portalSessionEnabled: false,
};

function apiError(status: number) {
  return normalizeApiError({ status, payload: null });
}

function render(ui: Parameters<typeof renderWithProviders>[0]) {
  return renderWithProviders(ui, { queryClient: createTestQueryClient() });
}

function usage(
  overrides: Partial<BillingUsageSummary> = {},
): BillingUsageSummary {
  return {
    range: { from: "2026-01-01", to: "2026-01-31" },
    documents_uploaded: null,
    indexed_documents: null,
    storage_used_gb: null,
    total_chunks: null,
    questions_asked: null,
    avg_confidence: null,
    avg_latency_ms: null,
    input_tokens: null,
    output_tokens: null,
    estimated_llm_cost_usd: null,
    evaluation_runs: null,
    agent_runs: null,
    connector_sync_jobs: null,
    failed_indexing_jobs: null,
    ...overrides,
  };
}

function contact(overrides: Partial<BillingContact> = {}): BillingContact {
  return {
    email: null,
    name: null,
    address_line1: null,
    address_line2: null,
    city: null,
    state: null,
    postal_code: null,
    country: null,
    tax_id: null,
    payment_method_summary: null,
    ...overrides,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe.each([
  {
    name: "UsageSummarySection",
    mock: mockApi.getBillingUsageSummary,
    ui: (c: BillingCapabilities) => <UsageSummarySection capabilities={c} />,
    loading: "Loading usage data...",
    unavailable: "Usage data is not available — deployment-controlled.",
  },
  {
    name: "QuotaSection",
    mock: mockApi.getBillingQuotas,
    ui: (c: BillingCapabilities) => <QuotaSection capabilities={c} />,
    loading: "Loading quota data...",
    unavailable: "Quota data is not available — deployment-controlled.",
  },
  {
    name: "InvoiceSection",
    mock: mockApi.getInvoices,
    ui: (c: BillingCapabilities) => <InvoiceSection capabilities={c} />,
    loading: "Loading invoices...",
    unavailable: "Invoice history is not available — deployment-controlled.",
  },
  {
    name: "BillingContactSection",
    mock: mockApi.getBillingContact,
    ui: (c: BillingCapabilities) => (
      <BillingContactSection capabilities={c} canViewBilling />
    ),
    loading: "Loading billing contact...",
    unavailable:
      "Billing contact details are not available — deployment-controlled.",
  },
])("$name request states", ({ mock, ui, loading, unavailable }) => {
  it("does not request when unavailable", () => {
    render(ui(DISABLED));
    expect(screen.getByText(unavailable)).toBeInTheDocument();
    expect(mock).not.toHaveBeenCalled();
  });

  it("shows loading", () => {
    mock.mockReturnValue(new Promise(() => {}));
    render(ui(ENABLED));
    expect(screen.getByText(loading)).toBeInTheDocument();
  });

  it("offers a retry when rate limited", async () => {
    mock.mockRejectedValue(apiError(429));
    render(ui(ENABLED));
    expect(await screen.findByText("Rate limit reached")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(mock).toHaveBeenCalledTimes(2));
  });

  it("offers a retry after other failures", async () => {
    mock.mockRejectedValue(new Error("billing backend broke"));
    render(ui(ENABLED));
    expect(
      await screen.findByText("billing backend broke"),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(mock).toHaveBeenCalledTimes(2));
  });
});

describe("UsageSummarySection values", () => {
  it("shows a restricted state on 403", async () => {
    mockApi.getBillingUsageSummary.mockRejectedValue(apiError(403));
    render(<UsageSummarySection capabilities={ENABLED} />);
    expect(
      await screen.findByText("Usage data restricted"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Back to dashboard" }),
    ).toHaveAttribute("href", "/dashboard");
  });

  it("shows dashes for every missing metric", async () => {
    mockApi.getBillingUsageSummary.mockResolvedValue(usage());
    render(<UsageSummarySection capabilities={ENABLED} />);
    await screen.findByText("Questions asked");
    expect(screen.getAllByText("—")).toHaveLength(12);
    expect(
      screen.queryByText("* LLM cost values are estimates only"),
    ).not.toBeInTheDocument();
  });

  it("formats metrics and requests the selected range", async () => {
    mockApi.getBillingUsageSummary.mockResolvedValue(
      usage({
        questions_asked: 1500,
        input_tokens: 2_500_000,
        output_tokens: 3_000_000_000,
        documents_uploaded: 12,
        indexed_documents: 9,
        storage_used_gb: 1500,
        evaluation_runs: 3,
        agent_runs: 4,
        connector_sync_jobs: 5,
        avg_latency_ms: 812.6,
        avg_confidence: 0.8125,
        estimated_llm_cost_usd: 12.5,
      }),
    );
    render(<UsageSummarySection capabilities={ENABLED} />);

    expect(await screen.findByText("1.5K")).toBeInTheDocument();
    for (const value of [
      "2.5M",
      "3.0B",
      "1.5 TB",
      "813ms",
      "81.3%",
      "$12.50",
      "* LLM cost values are estimates only",
    ]) {
      expect(screen.getByText(value)).toBeInTheDocument();
    }
    expect(screen.queryByText("—")).not.toBeInTheDocument();
    expect(mockApi.getBillingUsageSummary).toHaveBeenLastCalledWith("30d");

    const week = screen.getByRole("button", { name: "7 days" });
    await userEvent.click(week);
    expect(week).toHaveAttribute("aria-pressed", "true");
    await waitFor(() =>
      expect(mockApi.getBillingUsageSummary).toHaveBeenLastCalledWith("7d"),
    );
  });
});

describe("QuotaSection data", () => {
  it("reports an empty quota list", async () => {
    mockApi.getBillingQuotas.mockResolvedValue([]);
    render(<QuotaSection capabilities={ENABLED} />);
    expect(
      await screen.findByText("No quota data available."),
    ).toBeInTheDocument();
  });

  it("renders one progress bar per quota", async () => {
    mockApi.getBillingQuotas.mockResolvedValue([
      { resource: "seats", label: "Seats", used: 2, limit: 4, unit: "seats" },
      { resource: "q", label: "Questions", used: 1, limit: null, unit: "" },
    ]);
    render(<QuotaSection capabilities={ENABLED} />);
    expect(await screen.findByText("Seats")).toBeInTheDocument();
    expect(screen.getAllByRole("progressbar")).toHaveLength(2);
    expect(screen.getByText("2 / 4 seats")).toBeInTheDocument();
  });
});

describe("InvoiceSection data", () => {
  it("reports when there are no invoices", async () => {
    mockApi.getInvoices.mockResolvedValue([]);
    render(<InvoiceSection capabilities={ENABLED} />);
    expect(await screen.findByText("No invoices found.")).toBeInTheDocument();
  });

  it("renders the invoice table", async () => {
    mockApi.getInvoices.mockResolvedValue([
      {
        id: "inv-1",
        date: "2026-01-15T12:00:00Z",
        amount_usd: 49,
        status: "paid",
        download_url: null,
      },
    ]);
    render(<InvoiceSection capabilities={ENABLED} />);
    expect(await screen.findByText("inv-1")).toBeInTheDocument();
    expect(screen.getByText("$49.00")).toBeInTheDocument();
  });
});

describe("BillingContactSection data", () => {
  function values() {
    return screen.getAllByRole("definition").map((d) => d.textContent);
  }

  it("prefers the name, first address line, and payment summary", async () => {
    mockApi.getBillingContact.mockResolvedValue(
      contact({
        name: "Ada",
        email: "ada@example.com",
        address_line1: "1 Main St",
        address_line2: "Suite 2",
        payment_method_summary: "Visa 4242",
      }),
    );
    render(<BillingContactSection capabilities={ENABLED} canViewBilling />);
    await screen.findByText("Ada");
    expect(values()).toEqual([
      "Ada",
      "ada@example.com",
      "1 Main St",
      "Visa 4242",
    ]);
  });

  it("falls back to the email and second address line", async () => {
    mockApi.getBillingContact.mockResolvedValue(
      contact({ email: "b@example.com", address_line2: "Suite 9" }),
    );
    render(<BillingContactSection capabilities={ENABLED} canViewBilling />);
    await screen.findByText("Suite 9");
    expect(values()).toEqual([
      "b@example.com",
      "b@example.com",
      "Suite 9",
      "Managed securely in the billing portal",
    ]);
  });

  it("shows defaults without requesting when billing is not viewable", () => {
    render(
      <BillingContactSection capabilities={ENABLED} canViewBilling={false} />,
    );
    expect(values()).toEqual([
      "—",
      "—",
      "Not provided",
      "Managed securely in the billing portal",
    ]);
    expect(mockApi.getBillingContact).not.toHaveBeenCalled();
  });
});

describe("billing portal fallback and alerts", () => {
  it("links to the portal in a new tab", () => {
    render(
      <BillingPortalFallback
        portalUrl="https://billing.example.com"
        deploymentControlledLabel="Deployment-controlled"
      />,
    );
    const link = screen.getByRole("link", { name: /Open billing portal/ });
    expect(link).toHaveAttribute("href", "https://billing.example.com");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByText("Deployment-controlled")).toBeInTheDocument();
  });

  it("explains a missing portal URL", () => {
    render(
      <BillingPortalFallback
        portalUrl={null}
        deploymentControlledLabel="Deployment-controlled"
      />,
    );
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(
      screen.getByText(/No billing portal URL is configured/),
    ).toBeInTheDocument();
  });

  it("lists the five billing alerts", () => {
    render(<BillingNotificationsInfo />);
    for (const title of [
      "80% quota threshold",
      "90% quota threshold",
      "Quota exceeded",
      "Failed payments",
      "Invoice available",
    ]) {
      expect(screen.getByText(title)).toBeInTheDocument();
    }
  });
});

describe("PlanCard fallbacks", () => {
  const plan: BillingPlanInfo = {
    plan_name: "Team",
    status: "active",
    billing_cycle: null,
    renewal_date: null,
    trial_end_date: null,
    seats_used: null,
    seats_included: 5,
    storage_used_gb: null,
    storage_included_gb: 10,
    monthly_questions_used: null,
    monthly_questions_included: 100,
    token_allowance_used: null,
    token_allowance_included: null,
    evaluation_allowance_used: null,
    evaluation_allowance_included: null,
    agent_allowance_used: null,
    agent_allowance_included: null,
    connector_allowance_used: null,
    connector_allowance_included: null,
    can_manage_subscription: true,
    can_cancel_plan: false,
  };

  function card(portal: string | null) {
    return (
      <PlanCard
        plan={plan}
        canManageBilling
        billingPortalUrl={portal}
        deploymentControlledLabel="Deployment-controlled"
      />
    );
  }

  it("treats missing usage as zero and explains a missing portal", () => {
    vi.stubEnv("NEXT_PUBLIC_SETTINGS_BILLING_URL", "  ");
    render(card(null));
    expect(screen.getByText("0 / 5 seats")).toBeInTheDocument();
    expect(screen.getByText("0 / 100 questions")).toBeInTheDocument();
    expect(screen.getByText("0.0 GB / 10.0 GB")).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(
      screen.getByText(/No billing portal URL is configured/),
    ).toBeInTheDocument();
  });

  it("uses the deployment portal URL when none is passed", () => {
    vi.stubEnv(
      "NEXT_PUBLIC_SETTINGS_BILLING_URL",
      "https://env.example.com/billing",
    );
    render(card(null));
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(3);
    for (const link of links) {
      expect(link).toHaveAttribute("href", "https://env.example.com/billing");
    }
  });
});

describe("billing formatters", () => {
  it("dashes missing values and scales numbers", () => {
    expect(formatDate(null)).toBe("—");
    expect(formatStorageGb(null)).toBe("—");
    expect(formatStorageGb(2)).toBe("2.0 GB");
    expect(formatNumber(null)).toBe("—");
    expect(formatNumber(7)).toBe("7");
  });

  it("returns the raw date when locale formatting throws", () => {
    vi.spyOn(Date.prototype, "toLocaleDateString").mockImplementation(() => {
      throw new RangeError("bad locale");
    });
    expect(formatDate("2026-01-01")).toBe("2026-01-01");
  });
});
