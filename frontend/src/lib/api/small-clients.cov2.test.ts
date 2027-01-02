import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
}));

import { getChatToolsAvailability } from "@/lib/api/admin-chat-tools";
import { classifyAccountError } from "@/lib/api/auth-account";
import { apiErrorCode } from "@/lib/api/bots";
import { ApiClientError, normalizeApiError } from "@/lib/api/errors";
import { getObservabilitySnapshot } from "@/lib/api/observability";
import { getProviderObservabilitySnapshot } from "@/lib/api/provider-observability";
import { getPublicStatusSnapshot } from "@/lib/api/public-status";
import { exportTroubleshootingBundle } from "@/lib/api/troubleshooting-bundle";
import { exportUsageAdoption } from "@/lib/api/usage-adoption";
import { findWorkflowDocuments } from "@/lib/api/workflow-planner";
import { retryAgentRun } from "@/lib/api/agent";

function lastCall(): [string, Record<string, unknown> | undefined] {
  return apiRequest.mock.calls.at(-1) as [
    string,
    Record<string, unknown> | undefined,
  ];
}

function apiError(
  status: number,
  code: string | undefined,
  details?: unknown,
): ApiClientError {
  return normalizeApiError({
    status,
    payload: { error: { code, message: "m", details }, request_id: "req-9" },
  });
}

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({ ok: true });
});

describe("small API clients", () => {
  it("requests chat tool availability", async () => {
    await expect(getChatToolsAvailability()).resolves.toEqual({ ok: true });
    expect(lastCall()[0]).toBe("/admin/chat-tools/availability");
  });

  it("requests the public status snapshot without auth", async () => {
    await getPublicStatusSnapshot();
    expect(lastCall()).toEqual([
      "/status",
      {
        attachAuth: false,
        attachOrganizationId: false,
        cache: "no-store",
        retry: { maxRetries: 1 },
      },
    ]);
  });

  it("posts the troubleshooting bundle export as a blob", async () => {
    const blob = new Blob(["x"]);
    apiRequest.mockResolvedValue(blob);
    const req = { source_type: "document" } as never;
    await expect(exportTroubleshootingBundle(req)).resolves.toBe(blob);
    const [path, init] = lastCall();
    expect(path).toMatch(/\/export$/);
    expect(init).toEqual({ method: "POST", json: req, responseType: "blob" });
  });

  it("exports usage adoption with and without a query", async () => {
    await exportUsageAdoption();
    expect(lastCall()[0]).toMatch(/\/export$/);
    expect(lastCall()[1]).toMatchObject({
      method: "GET",
      responseType: "blob",
      retry: false,
    });
    await exportUsageAdoption({ days: 7 } as never);
    expect(lastCall()[1]?.query).toBeDefined();
  });

  it("finds the documents of a task with safe auth retry", async () => {
    apiRequest.mockResolvedValue({ documents: [{ document_id: "d-1" }] });
    expect(await findWorkflowDocuments("Compare")).toEqual([
      { document_id: "d-1" },
    ]);
    expect(lastCall()).toEqual([
      "/agent/workflows/documents",
      { method: "POST", json: { question: "Compare" }, authRetry: "safe" },
    ]);
  });

  it("tries a failed agent run again", async () => {
    await retryAgentRun("run/1");
    expect(lastCall()).toEqual([
      "/agent/runs/run%2F1/retry",
      { method: "POST", authRetry: "safe" },
    ]);
  });

  it("builds observability urls with and without a range", async () => {
    await getObservabilitySnapshot();
    expect(lastCall()[0]).toBe("/admin/observability");
    await getObservabilitySnapshot({ from: "a", to: "b" });
    expect(lastCall()[0]).toBe("/admin/observability?from=a&to=b");
    await getObservabilitySnapshot({ from: "a" });
    expect(lastCall()[0]).toBe("/admin/observability?from=a");
    await getObservabilitySnapshot({ to: "b" });
    expect(lastCall()[0]).toBe("/admin/observability?to=b");

    await getProviderObservabilitySnapshot();
    expect(lastCall()[0]).toBe("/admin/provider-observability");
    await getProviderObservabilitySnapshot({ from: "a", to: "b" });
    expect(lastCall()[0]).toBe("/admin/provider-observability?from=a&to=b");
    await getProviderObservabilitySnapshot({ from: "a" });
    expect(lastCall()[0]).toBe("/admin/provider-observability?from=a");
    await getProviderObservabilitySnapshot({ to: "b" });
    expect(lastCall()[0]).toBe("/admin/provider-observability?to=b");
  });
});

describe("classifyAccountError", () => {
  it("returns a generic result for non-API errors", () => {
    expect(classifyAccountError(new Error("x"))).toEqual({
      kind: "generic",
      violations: [],
      retryAfterSeconds: null,
      requestId: null,
    });
  });

  it("maps an invalid token", () => {
    expect(
      classifyAccountError(apiError(400, "invalid_or_expired_token")),
    ).toMatchObject({ kind: "invalid_token", requestId: "req-9" });
  });

  it("keeps only known password violations and tolerates missing lists", () => {
    expect(
      classifyAccountError(
        apiError(400, "password_policy_failed", {
          violations: ["too_short", "bogus", "breached"],
        }),
      ),
    ).toMatchObject({ kind: "policy", violations: ["too_short", "breached"] });
    expect(
      classifyAccountError(apiError(400, "password_policy_failed", {})),
    ).toMatchObject({ kind: "policy", violations: [] });
  });

  it("maps rate limits with a usable or unusable retry-after", () => {
    expect(
      classifyAccountError(
        apiError(429, "rate_limited", { retry_after_seconds: 30 }),
      ),
    ).toMatchObject({ kind: "rate_limited", retryAfterSeconds: 30 });
    expect(
      classifyAccountError(
        apiError(429, "rate_limited", { retry_after_seconds: 0 }),
      ),
    ).toMatchObject({ kind: "rate_limited", retryAfterSeconds: null });
    expect(classifyAccountError(apiError(429, undefined))).toMatchObject({
      kind: "rate_limited",
      retryAfterSeconds: null,
    });
  });

  it("ignores array details", () => {
    const err = apiError(429, "rate_limited");
    Object.defineProperty(err, "details", { value: [1] });
    expect(classifyAccountError(err)).toMatchObject({
      kind: "rate_limited",
      retryAfterSeconds: null,
    });
  });

  it("maps validation errors and falls back to generic", () => {
    expect(classifyAccountError(apiError(422, undefined))).toMatchObject({
      kind: "validation",
      requestId: "req-9",
    });
    expect(classifyAccountError(apiError(500, undefined))).toMatchObject({
      kind: "generic",
      requestId: "req-9",
    });
  });
});

describe("apiErrorCode", () => {
  it("returns null for non-API errors", () => {
    expect(apiErrorCode(new Error("x"))).toBeNull();
  });

  it("prefers a code from structured details", () => {
    expect(apiErrorCode(apiError(400, "outer", { code: "inner" }))).toBe(
      "inner",
    );
  });

  it("falls back to the error code, or null when it is not a string", () => {
    expect(apiErrorCode(apiError(400, "outer", { code: 5 }))).toBe("outer");
    const nullDetails = apiError(400, "outer");
    Object.defineProperty(nullDetails, "details", { value: null });
    expect(apiErrorCode(nullDetails)).toBe("outer");
    const err = apiError(400, "outer");
    Object.defineProperty(err, "code", { value: 42 });
    expect(apiErrorCode(err)).toBeNull();
  });
});
