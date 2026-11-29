import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
}));

const env: Record<string, string | undefined> = {};
vi.mock("@/lib/public-env", () => ({
  publicEnv: (key: string, fallback?: string) => env[key] ?? fallback,
}));

const runtime = { allowUnavailable: false };
vi.mock("@/lib/runtime-config", () => ({
  getFrontendRuntimeConfig: () => ({
    features: { unavailableBackendEndpoints: runtime.allowUnavailable },
  }),
}));

import * as billing from "@/lib/api/billing";

const KEYS = {
  plan: "NEXT_PUBLIC_BILLING_PLAN_URL",
  usage: "NEXT_PUBLIC_BILLING_USAGE_URL",
  quotas: "NEXT_PUBLIC_BILLING_QUOTAS_URL",
  invoices: "NEXT_PUBLIC_BILLING_INVOICES_URL",
  contact: "NEXT_PUBLIC_BILLING_CONTACT_URL",
  updateContact: "NEXT_PUBLIC_BILLING_CONTACT_UPDATE_URL",
  portal: "NEXT_PUBLIC_BILLING_PORTAL_SESSION_URL",
};

beforeEach(() => {
  apiRequest.mockReset();
  for (const k of Object.keys(env)) delete env[k];
  runtime.allowUnavailable = false;
});

describe("billing capabilities", () => {
  it("requires the core endpoints when unavailable endpoints are not allowed", () => {
    env[KEYS.plan] = "/p";
    env[KEYS.invoices] = "/i";
    expect(billing.getBillingCapabilities()).toEqual({
      planEnabled: false,
      usageEnabled: false,
      quotasEnabled: false,
      invoicesEnabled: false,
      billingContactEnabled: false,
      updateBillingContactEnabled: false,
      portalSessionEnabled: false,
    });

    env[KEYS.usage] = "/u";
    env[KEYS.quotas] = " /q ";
    env[KEYS.contact] = "/c";
    expect(billing.getBillingCapabilities()).toEqual({
      planEnabled: true,
      usageEnabled: true,
      quotasEnabled: true,
      invoicesEnabled: true,
      billingContactEnabled: true,
      updateBillingContactEnabled: false,
      portalSessionEnabled: false,
    });

    env[KEYS.updateContact] = "/uc";
    env[KEYS.portal] = "/ps";
    const caps = billing.getBillingCapabilities();
    expect(caps.updateBillingContactEnabled).toBe(true);
    expect(caps.portalSessionEnabled).toBe(true);
  });

  it("reports each endpoint independently when unavailable endpoints are allowed", () => {
    runtime.allowUnavailable = true;
    env[KEYS.invoices] = "/i";
    env[KEYS.portal] = "   ";
    const caps = billing.getBillingCapabilities();
    expect(caps.invoicesEnabled).toBe(true);
    expect(caps.planEnabled).toBe(false);
    expect(caps.portalSessionEnabled).toBe(false);
  });
});

describe("billing normalizers", () => {
  it("falls back safely for malformed plan payloads", async () => {
    env[KEYS.plan] = "/plan";
    apiRequest.mockResolvedValue([1, 2]);
    const plan = await billing.getBillingPlanInfo();
    expect(plan).toMatchObject({
      plan_name: "Unknown",
      status: "unknown",
      billing_cycle: null,
      renewal_date: null,
      seats_used: null,
      can_manage_subscription: false,
      can_cancel_plan: false,
    });
    expect(apiRequest).toHaveBeenCalledWith("/plan", {
      method: "GET",
      retry: false,
    });

    apiRequest.mockResolvedValue({
      plan_name: "Pro",
      status: "past_due",
      billing_cycle: "annual",
      renewal_date: "  2026-01-01 ",
      seats_used: Number.NaN,
      can_manage_subscription: true,
    });
    const ok = await billing.getBillingPlanInfo();
    expect(ok).toMatchObject({
      plan_name: "Pro",
      status: "past_due",
      billing_cycle: "annual",
      renewal_date: "2026-01-01",
      seats_used: null,
      can_manage_subscription: true,
    });
    apiRequest.mockResolvedValue({ billing_cycle: "monthly" });
    expect((await billing.getBillingPlanInfo()).billing_cycle).toBe("monthly");
  });

  it("normalizes quota payloads from arrays, items and garbage", async () => {
    env[KEYS.quotas] = "/quotas";
    apiRequest.mockResolvedValue([{ resource: "r", label: "L", used: 3 }]);
    expect(await billing.getBillingQuotas()).toEqual([
      { resource: "r", label: "L", used: 3, limit: null, unit: "" },
    ]);
    apiRequest.mockResolvedValue({
      items: [{ resource: "x", used: "bad", limit: 5, unit: "gb" }],
    });
    expect(await billing.getBillingQuotas()).toEqual([
      { resource: "x", label: "", used: 0, limit: 5, unit: "gb" },
    ]);
    apiRequest.mockResolvedValue({ nope: true });
    expect(await billing.getBillingQuotas()).toEqual([]);
  });

  it("normalizes invoice payloads from arrays, items and garbage", async () => {
    env[KEYS.invoices] = "/invoices";
    apiRequest.mockResolvedValue([
      {
        id: "i1",
        date: "d",
        amount_usd: 12,
        status: "paid",
        download_url: " u ",
      },
    ]);
    expect(await billing.getInvoices()).toEqual([
      {
        id: "i1",
        date: "d",
        amount_usd: 12,
        status: "paid",
        download_url: "u",
      },
    ]);
    apiRequest.mockResolvedValue({ items: [{ id: "i2", status: "weird" }] });
    expect(await billing.getInvoices()).toEqual([
      { id: "i2", date: "", amount_usd: 0, status: "open", download_url: null },
    ]);
    apiRequest.mockResolvedValue(null);
    expect(await billing.getInvoices()).toEqual([]);
  });

  it("throws a typed error when an endpoint is not configured", async () => {
    await expect(billing.getBillingQuotas()).rejects.toSatisfy(
      billing.isBillingEndpointUnavailableError,
    );
    await expect(billing.getInvoices()).rejects.toMatchObject({
      endpointKey: "invoicesEnabled",
    });
    expect(apiRequest).not.toHaveBeenCalled();
  });
});
