import type { Served, WithRequired } from "@/lib/api/schema-helpers";
import type { components } from "@/lib/api/generated/schema";

import { apiRequest } from "@/lib/api/request";
import { getFrontendRuntimeConfig } from "@/lib/runtime-config";
import { publicEnv } from "@/lib/public-env";

type Schemas = components["schemas"];

function trimToNull(value: string | undefined): string | null {
  const trimmed = value?.trim();
  return trimmed && trimmed.length > 0 ? trimmed : null;
}

// ── Capabilities ──────────────────────────────────────────────────────────────

export type BillingCapabilities = {
  planEnabled: boolean;
  usageEnabled: boolean;
  quotasEnabled: boolean;
  invoicesEnabled: boolean;
  billingContactEnabled: boolean;
  updateBillingContactEnabled: boolean;
  portalSessionEnabled: boolean;
};

function getBillingEndpoints() {
  return {
    planUrl: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_BILLING_PLAN_URL",
        process.env.NEXT_PUBLIC_BILLING_PLAN_URL,
      ),
    ),
    usageUrl: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_BILLING_USAGE_URL",
        process.env.NEXT_PUBLIC_BILLING_USAGE_URL,
      ),
    ),
    quotasUrl: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_BILLING_QUOTAS_URL",
        process.env.NEXT_PUBLIC_BILLING_QUOTAS_URL,
      ),
    ),
    invoicesUrl: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_BILLING_INVOICES_URL",
        process.env.NEXT_PUBLIC_BILLING_INVOICES_URL,
      ),
    ),
    billingContactUrl: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_BILLING_CONTACT_URL",
        process.env.NEXT_PUBLIC_BILLING_CONTACT_URL,
      ),
    ),
    updateBillingContactUrl: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_BILLING_CONTACT_UPDATE_URL",
        process.env.NEXT_PUBLIC_BILLING_CONTACT_UPDATE_URL,
      ),
    ),
    portalSessionUrl: trimToNull(
      publicEnv(
        "NEXT_PUBLIC_BILLING_PORTAL_SESSION_URL",
        process.env.NEXT_PUBLIC_BILLING_PORTAL_SESSION_URL,
      ),
    ),
  };
}

export function getBillingCapabilities(): BillingCapabilities {
  const e = getBillingEndpoints();
  const allowUnavailable =
    getFrontendRuntimeConfig().features.unavailableBackendEndpoints;

  if (!allowUnavailable) {
    const core = Boolean(e.planUrl && e.usageUrl && e.quotasUrl);
    return {
      planEnabled: core,
      usageEnabled: core,
      quotasEnabled: core,
      invoicesEnabled: core && Boolean(e.invoicesUrl),
      billingContactEnabled: core && Boolean(e.billingContactUrl),
      updateBillingContactEnabled: core && Boolean(e.updateBillingContactUrl),
      portalSessionEnabled: core && Boolean(e.portalSessionUrl),
    };
  }

  return {
    planEnabled: Boolean(e.planUrl),
    usageEnabled: Boolean(e.usageUrl),
    quotasEnabled: Boolean(e.quotasUrl),
    invoicesEnabled: Boolean(e.invoicesUrl),
    billingContactEnabled: Boolean(e.billingContactUrl),
    updateBillingContactEnabled: Boolean(e.updateBillingContactUrl),
    portalSessionEnabled: Boolean(e.portalSessionUrl),
  };
}

export class BillingEndpointUnavailableError extends Error {
  readonly endpointKey: keyof BillingCapabilities;

  constructor(endpointKey: keyof BillingCapabilities) {
    super("Billing endpoint is not configured");
    this.name = "BillingEndpointUnavailableError";
    this.endpointKey = endpointKey;
  }
}

export function isBillingEndpointUnavailableError(
  error: unknown,
): error is BillingEndpointUnavailableError {
  return error instanceof BillingEndpointUnavailableError;
}

// ── Types ─────────────────────────────────────────────────────────────────────

export type BillingPlanStatus = Served<Schemas["BillingPlanStatus"]>;

export type BillingCycle = Served<Schemas["BillingCycle"]>;

export type BillingPlanInfo = Served<Schemas["BillingPlanInfo"]>;

export type BillingDateRange = Served<Schemas["BillingDateRange"]>;

export type BillingUsageSummary = Served<Schemas["BillingUsageSummary"]>;

export type BillingQuota = Served<Schemas["BillingQuota"]>;

export type InvoiceStatus = Served<Schemas["InvoiceStatus"]>;

export type Invoice = Served<Schemas["Invoice"]>;

export type BillingContact = Served<Schemas["BillingContact"]>;

// ── Normalization ─────────────────────────────────────────────────────────────

type RawRecord = Record<string, unknown>;

function toRaw(payload: unknown): RawRecord {
  return typeof payload === "object" &&
    payload !== null &&
    !Array.isArray(payload)
    ? (payload as RawRecord)
    : {};
}

function asString(v: unknown, fallback = ""): string {
  return typeof v === "string" ? v : fallback;
}

function asStringOrNull(v: unknown): string | null {
  if (typeof v === "string" && v.trim().length > 0) return v.trim();
  return null;
}

function asNumberOrNull(v: unknown): number | null {
  if (typeof v === "number" && Number.isFinite(v)) return v;
  return null;
}

function asBoolean(v: unknown, fallback: boolean): boolean {
  return typeof v === "boolean" ? v : fallback;
}

function asPlanStatus(v: unknown): BillingPlanStatus {
  const valid: BillingPlanStatus[] = [
    "active",
    "trialing",
    "past_due",
    "cancelled",
    "free",
    "self_hosted",
    "unknown",
  ];
  return (valid as string[]).includes(v as string)
    ? (v as BillingPlanStatus)
    : "unknown";
}

function asBillingCycle(v: unknown): BillingCycle | null {
  if (v === "monthly" || v === "annual") return v;
  return null;
}

function asInvoiceStatus(v: unknown): InvoiceStatus {
  const valid: InvoiceStatus[] = ["paid", "open", "void", "uncollectible"];
  return (valid as string[]).includes(v as string)
    ? (v as InvoiceStatus)
    : "open";
}

function normalizePlanInfo(payload: unknown): BillingPlanInfo {
  const r = toRaw(payload);
  return {
    plan_name: asString(r.plan_name, "Unknown"),
    status: asPlanStatus(r.status),
    billing_cycle: asBillingCycle(r.billing_cycle),
    renewal_date: asStringOrNull(r.renewal_date),
    trial_end_date: asStringOrNull(r.trial_end_date),
    seats_used: asNumberOrNull(r.seats_used),
    seats_included: asNumberOrNull(r.seats_included),
    storage_used_gb: asNumberOrNull(r.storage_used_gb),
    storage_included_gb: asNumberOrNull(r.storage_included_gb),
    monthly_questions_used: asNumberOrNull(r.monthly_questions_used),
    monthly_questions_included: asNumberOrNull(r.monthly_questions_included),
    token_allowance_used: asNumberOrNull(r.token_allowance_used),
    token_allowance_included: asNumberOrNull(r.token_allowance_included),
    evaluation_allowance_used: asNumberOrNull(r.evaluation_allowance_used),
    evaluation_allowance_included: asNumberOrNull(
      r.evaluation_allowance_included,
    ),
    agent_allowance_used: asNumberOrNull(r.agent_allowance_used),
    agent_allowance_included: asNumberOrNull(r.agent_allowance_included),
    connector_allowance_used: asNumberOrNull(r.connector_allowance_used),
    connector_allowance_included: asNumberOrNull(
      r.connector_allowance_included,
    ),
    can_manage_subscription: asBoolean(r.can_manage_subscription, false),
    can_cancel_plan: asBoolean(r.can_cancel_plan, false),
  };
}

function normalizeUsageSummary(payload: unknown): BillingUsageSummary {
  const r = toRaw(payload);
  const range = toRaw(r.range);
  return {
    range: {
      from: asString(range.from),
      to: asString(range.to),
    },
    documents_uploaded: asNumberOrNull(r.documents_uploaded),
    indexed_documents: asNumberOrNull(r.indexed_documents),
    storage_used_gb: asNumberOrNull(r.storage_used_gb),
    total_chunks: asNumberOrNull(r.total_chunks),
    questions_asked: asNumberOrNull(r.questions_asked),
    avg_confidence: asNumberOrNull(r.avg_confidence),
    avg_latency_ms: asNumberOrNull(r.avg_latency_ms),
    input_tokens: asNumberOrNull(r.input_tokens),
    output_tokens: asNumberOrNull(r.output_tokens),
    estimated_llm_cost_usd: asNumberOrNull(r.estimated_llm_cost_usd),
    evaluation_runs: asNumberOrNull(r.evaluation_runs),
    agent_runs: asNumberOrNull(r.agent_runs),
    connector_sync_jobs: asNumberOrNull(r.connector_sync_jobs),
    failed_indexing_jobs: asNumberOrNull(r.failed_indexing_jobs),
  };
}

function normalizeQuota(payload: unknown): BillingQuota {
  const r = toRaw(payload);
  return {
    resource: asString(r.resource),
    label: asString(r.label),
    used: asNumberOrNull(r.used) ?? 0,
    limit: asNumberOrNull(r.limit),
    unit: asString(r.unit, ""),
  };
}

function normalizeInvoice(payload: unknown): Invoice {
  const r = toRaw(payload);
  return {
    id: asString(r.id),
    date: asString(r.date),
    amount_usd: asNumberOrNull(r.amount_usd) ?? 0,
    status: asInvoiceStatus(r.status),
    download_url: asStringOrNull(r.download_url),
  };
}

function normalizeBillingContact(payload: unknown): BillingContact {
  const r = toRaw(payload);
  return {
    email: asStringOrNull(r.email),
    name: asStringOrNull(r.name),
    address_line1: asStringOrNull(r.address_line1),
    address_line2: asStringOrNull(r.address_line2),
    city: asStringOrNull(r.city),
    state: asStringOrNull(r.state),
    postal_code: asStringOrNull(r.postal_code),
    country: asStringOrNull(r.country),
    tax_id: asStringOrNull(r.tax_id),
    payment_method_summary: asStringOrNull(r.payment_method_summary),
  };
}

// ── API functions ─────────────────────────────────────────────────────────────

export async function getBillingPlanInfo(): Promise<BillingPlanInfo> {
  const { planUrl } = getBillingEndpoints();
  if (!planUrl) throw new BillingEndpointUnavailableError("planEnabled");
  const payload = await apiRequest<unknown>(planUrl, {
    method: "GET",
    retry: false,
  });
  return normalizePlanInfo(payload);
}

export async function getBillingUsageSummary(
  range: BillingDateRange = "30d",
): Promise<BillingUsageSummary> {
  const { usageUrl } = getBillingEndpoints();
  if (!usageUrl) throw new BillingEndpointUnavailableError("usageEnabled");
  const payload = await apiRequest<unknown>(usageUrl, {
    method: "GET",
    query: { range },
    retry: false,
  });
  return normalizeUsageSummary(payload);
}

export async function getBillingQuotas(): Promise<BillingQuota[]> {
  const { quotasUrl } = getBillingEndpoints();
  if (!quotasUrl) throw new BillingEndpointUnavailableError("quotasEnabled");
  const payload = await apiRequest<unknown>(quotasUrl, {
    method: "GET",
    retry: false,
  });
  if (Array.isArray(payload)) {
    return payload.map(normalizeQuota);
  }
  const r = toRaw(payload);
  if (Array.isArray(r.items)) {
    return (r.items as unknown[]).map(normalizeQuota);
  }
  return [];
}

export async function getInvoices(): Promise<Invoice[]> {
  const { invoicesUrl } = getBillingEndpoints();
  if (!invoicesUrl)
    throw new BillingEndpointUnavailableError("invoicesEnabled");
  const payload = await apiRequest<unknown>(invoicesUrl, {
    method: "GET",
    retry: false,
  });
  if (Array.isArray(payload)) {
    return payload.map(normalizeInvoice);
  }
  const r = toRaw(payload);
  if (Array.isArray(r.items)) {
    return (r.items as unknown[]).map(normalizeInvoice);
  }
  return [];
}

export async function getBillingContact(): Promise<BillingContact> {
  const { billingContactUrl } = getBillingEndpoints();
  if (!billingContactUrl)
    throw new BillingEndpointUnavailableError("billingContactEnabled");
  const payload = await apiRequest<unknown>(billingContactUrl, {
    method: "GET",
    retry: false,
  });
  return normalizeBillingContact(payload);
}

export async function updateBillingContact(
  data: Partial<BillingContact>,
): Promise<BillingContact> {
  const { updateBillingContactUrl } = getBillingEndpoints();
  if (!updateBillingContactUrl)
    throw new BillingEndpointUnavailableError("updateBillingContactEnabled");
  const payload = await apiRequest<unknown>(updateBillingContactUrl, {
    method: "PATCH",
    json: data,
    retry: false,
  });
  return normalizeBillingContact(payload);
}

export type BillingPortalSession = Served<Schemas["BillingPortalSession"]>;

export async function createBillingPortalSession(): Promise<BillingPortalSession> {
  const { portalSessionUrl } = getBillingEndpoints();
  if (!portalSessionUrl)
    throw new BillingEndpointUnavailableError("portalSessionEnabled");
  const payload = await apiRequest<unknown>(portalSessionUrl, {
    method: "POST",
    retry: false,
  });
  const r = toRaw(payload);
  return {
    url: asString(r.url),
    expires_at: asStringOrNull(r.expires_at),
  };
}

// ── Payments (0.9.0, R09-03) ──────────────────────────────────────────────────
//
// Fixed backend paths (no deployment URL needed). With BILLING_PROVIDER=none the commands
// answer 409 {code: "payments_not_configured"} and `payments_enabled` is false, so the tab
// keeps its earlier look.

export type BillingInterval = Served<Schemas["BillingInterval"]>;
export type BillingCatalogPlan = Served<Schemas["BillingCatalogPlan"]>;
export type BillingPlansResponse = Served<Schemas["BillingPlansResponse"]>;
export type BillingSubscriptionInfo = Served<
  Schemas["BillingSubscriptionInfo"]
>;
export type BillingSubscriptionResponse = Served<
  Schemas["BillingSubscriptionResponse"]
>;
export type CheckoutSessionResponse = Served<
  Schemas["CheckoutSessionResponse"]
>;
export type PlanChangePreview = Served<Schemas["PlanChangePreviewResponse"]>;
export type PlanChangeRequest = WithRequired<
  Schemas["PlanChangeRequest"],
  "interval"
>;

const LIVE_SUBSCRIPTION_STATUSES = new Set([
  "active",
  "trialing",
  "past_due",
  "unpaid",
]);

export function isLiveSubscription(
  subscription: BillingSubscriptionInfo | null | undefined,
): subscription is BillingSubscriptionInfo {
  return Boolean(
    subscription && LIVE_SUBSCRIPTION_STATUSES.has(subscription.status),
  );
}

/** A fresh key per user action; a retry of the same action reuses it. */
export function newIdempotencyKey(): string {
  const random =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 14)}`;
  return `ui-${random}`;
}

/** Checkout and portal redirects go only to absolute https URLs. */
export function isSafeRedirectUrl(url: string | null | undefined): boolean {
  if (!url) return false;
  try {
    return new URL(url).protocol === "https:";
  } catch {
    return false;
  }
}

export async function getBillingPlans(): Promise<BillingPlansResponse> {
  return apiRequest<BillingPlansResponse>("/billing/plans", {
    method: "GET",
    retry: false,
  });
}

export async function getBillingSubscription(): Promise<BillingSubscriptionResponse> {
  return apiRequest<BillingSubscriptionResponse>("/billing/subscription", {
    method: "GET",
    retry: false,
  });
}

export async function createCheckoutSession(
  body: PlanChangeRequest,
  idempotencyKey: string,
): Promise<CheckoutSessionResponse> {
  return apiRequest<CheckoutSessionResponse>("/billing/checkout-session", {
    method: "POST",
    json: body,
    headers: { "Idempotency-Key": idempotencyKey },
    retry: false,
  });
}

export async function previewPlanChange(
  body: PlanChangeRequest,
): Promise<PlanChangePreview> {
  return apiRequest<PlanChangePreview>("/billing/subscription/preview-change", {
    method: "POST",
    json: body,
    retry: false,
  });
}

export async function changePlan(
  body: PlanChangeRequest,
  idempotencyKey: string,
): Promise<BillingSubscriptionResponse> {
  return apiRequest<BillingSubscriptionResponse>(
    "/billing/subscription/change",
    {
      method: "POST",
      json: body,
      headers: { "Idempotency-Key": idempotencyKey },
      retry: false,
    },
  );
}

export async function cancelSubscription(
  idempotencyKey: string,
): Promise<BillingSubscriptionResponse> {
  return apiRequest<BillingSubscriptionResponse>(
    "/billing/subscription/cancel",
    {
      method: "POST",
      json: { at_period_end: true },
      headers: { "Idempotency-Key": idempotencyKey },
      retry: false,
    },
  );
}

export async function resumeSubscription(
  idempotencyKey: string,
): Promise<BillingSubscriptionResponse> {
  return apiRequest<BillingSubscriptionResponse>(
    "/billing/subscription/resume",
    {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      retry: false,
    },
  );
}

/** The provider's hosted Customer Portal (payment method, invoices, cancellation). */
export async function createPaymentsPortalSession(): Promise<BillingPortalSession> {
  return apiRequest<BillingPortalSession>("/billing/portal-session", {
    method: "POST",
    retry: false,
  });
}
