import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import {
  classifyAccountError,
  readTokenFromHash,
  requestPasswordReset,
  resendVerificationEmail,
  resetPassword,
  verifyEmail,
} from "@/lib/api/auth-account";
import { getFrontendRuntimeConfig } from "@/lib/runtime-config";

const api = getFrontendRuntimeConfig().apiUrl.replace(/\/$/, "");
const bodies: Array<{ path: string; body: unknown; auth: string | null }> = [];

function envelope(status: number, detail: Record<string, unknown>) {
  return HttpResponse.json(
    {
      error: {
        code: detail.code,
        message: detail.message ?? "error",
        request_id: "req-123",
        details: detail,
      },
      detail,
    },
    { status, headers: { "X-Request-ID": "req-123" } },
  );
}

const server = setupServer(
  http.post(`${api}/auth/:action`, async ({ request, params }) => {
    const body = (await request.json()) as Record<string, unknown>;
    bodies.push({
      path: String(params.action),
      body,
      auth: request.headers.get("authorization"),
    });
    if (body.email === "limited@example.com") {
      return envelope(429, {
        code: "rate_limit_exceeded",
        retry_after_seconds: 42,
      });
    }
    if (body.token === "bad") {
      return envelope(400, { code: "invalid_or_expired_token" });
    }
    if (body.new_password === "password") {
      return envelope(422, {
        code: "password_policy_failed",
        violations: ["breached", "not_a_code"],
      });
    }
    if (params.action === "reset-password") {
      return HttpResponse.json({ reset: true });
    }
    if (params.action === "verify-email") {
      return HttpResponse.json({ verified: true });
    }
    return HttpResponse.json({ accepted: true }, { status: 202 });
  }),
);

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  server.resetHandlers();
  bodies.length = 0;
});
afterAll(() => server.close());

describe("auth-account client", () => {
  it("posts each request without credentials", async () => {
    await expect(requestPasswordReset(" a@example.com ")).resolves.toEqual({
      accepted: true,
    });
    await expect(resendVerificationEmail("b@example.com")).resolves.toEqual({
      accepted: true,
    });
    await expect(resetPassword("tok", "new-password-1")).resolves.toEqual({
      reset: true,
    });
    await expect(verifyEmail("tok")).resolves.toEqual({ verified: true });
    expect(bodies.map((entry) => entry.path)).toEqual([
      "forgot-password",
      "resend-verification",
      "reset-password",
      "verify-email",
    ]);
    expect(bodies[0].body).toEqual({ email: "a@example.com" });
    expect(bodies[2].body).toEqual({
      token: "tok",
      new_password: "new-password-1",
    });
    expect(bodies.every((entry) => entry.auth === null)).toBe(true);
  });

  it("classifies invalid tokens, policy failures, and rate limits", async () => {
    const invalid = await verifyEmail("bad").catch((error) => error);
    expect(classifyAccountError(invalid)).toMatchObject({
      kind: "invalid_token",
      requestId: "req-123",
    });

    const policy = await resetPassword("tok", "password").catch((e) => e);
    expect(classifyAccountError(policy)).toMatchObject({
      kind: "policy",
      violations: ["breached"],
    });

    const limited = await requestPasswordReset("limited@example.com").catch(
      (e) => e,
    );
    expect(classifyAccountError(limited)).toMatchObject({
      kind: "rate_limited",
      retryAfterSeconds: 42,
    });
  });

  it("treats unknown failures as generic", () => {
    expect(classifyAccountError(new Error("boom"))).toEqual({
      kind: "generic",
      violations: [],
      retryAfterSeconds: null,
      requestId: null,
    });
  });

  it("reads the token from a fragment", () => {
    expect(readTokenFromHash("#token=abc_DEF-1")).toBe("abc_DEF-1");
    expect(readTokenFromHash("token=xyz")).toBe("xyz");
    expect(readTokenFromHash("#other=1")).toBeNull();
    expect(readTokenFromHash("")).toBeNull();
  });
});
