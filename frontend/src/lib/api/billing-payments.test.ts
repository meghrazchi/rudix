import { afterEach, describe, expect, it, vi } from "vitest";

import {
  isLiveSubscription,
  isSafeRedirectUrl,
  newIdempotencyKey,
  type BillingSubscriptionInfo,
} from "@/lib/api/billing";
import { formatMinorAmount } from "@/components/settings/billing/paymentFormat";
import {
  readCheckoutReturn,
  redirectToProvider,
} from "@/components/settings/billing/redirect";

const base: BillingSubscriptionInfo = {
  plan_key: "team",
  plan_name: "Team",
  status: "active",
  interval: "month",
  current_period_start: null,
  current_period_end: null,
  cancel_at_period_end: false,
  grace_until: null,
};

describe("payment helpers", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    window.history.replaceState(null, "", "/");
  });

  it("accepts only absolute https redirect URLs", () => {
    expect(isSafeRedirectUrl("https://checkout.stripe.com/c/pay/x")).toBe(true);
    expect(isSafeRedirectUrl("http://checkout.stripe.com/c/pay/x")).toBe(false);
    expect(isSafeRedirectUrl("javascript:alert(1)")).toBe(false);
    expect(isSafeRedirectUrl("/settings")).toBe(false);
    expect(isSafeRedirectUrl("")).toBe(false);
    expect(isSafeRedirectUrl(null)).toBe(false);
  });

  it("treats active, trialing and dunning statuses as live", () => {
    for (const status of ["active", "trialing", "past_due", "unpaid"]) {
      expect(isLiveSubscription({ ...base, status })).toBe(true);
    }
    for (const status of ["canceled", "incomplete", "incomplete_expired"]) {
      expect(isLiveSubscription({ ...base, status })).toBe(false);
    }
    expect(isLiveSubscription(null)).toBe(false);
  });

  it("creates distinct idempotency keys, with or without randomUUID", () => {
    const a = newIdempotencyKey();
    const b = newIdempotencyKey();
    expect(a).not.toEqual(b);
    expect(a).toMatch(/^ui-/);
    vi.stubGlobal("crypto", {});
    expect(newIdempotencyKey()).toMatch(/^ui-[a-z0-9]+-[a-z0-9]+$/);
  });

  it("formats minor units, zero-decimal currencies and unknown codes", () => {
    expect(formatMinorAmount(4900, "usd")).toContain("49.00");
    expect(formatMinorAmount(500, "jpy")).toContain("500");
    expect(formatMinorAmount(500, "jpy")).not.toContain("5.00");
    expect(formatMinorAmount(1234, "not-a-code")).toBe("12.34 NOT-A-CODE");
  });

  it("reads the checkout return parameter", () => {
    window.history.replaceState(null, "", "/settings?checkout=success");
    expect(readCheckoutReturn()).toBe("success");
    window.history.replaceState(null, "", "/settings?checkout=cancel");
    expect(readCheckoutReturn()).toBe("cancel");
    window.history.replaceState(null, "", "/settings?checkout=other");
    expect(readCheckoutReturn()).toBeNull();
  });

  it("redirects through window.location.assign", () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    redirectToProvider("https://checkout.stripe.com/c/pay/x");
    expect(assign).toHaveBeenCalledWith("https://checkout.stripe.com/c/pay/x");
  });
});
