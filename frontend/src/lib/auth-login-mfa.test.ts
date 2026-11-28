import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  disableTotp,
  getMfaStatus,
  recoveryCodesFile,
  regenerateRecoveryCodes,
  requestStepUp,
  resetTeamMemberMfa,
  startTotpEnrolment,
  confirmTotpEnrolment,
  verifyMfaChallenge,
  startLoginEnrolment,
  confirmLoginEnrolment,
  stepUpHeaders,
} from "@/lib/api/mfa";
import {
  sessionFromMfaResponse,
  startLogin,
  startLoginSession,
} from "@/lib/auth-login";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const CHALLENGE = {
  mfa_required: true,
  challenge_token: "challenge-1",
  methods: ["totp", "recovery_code", "sms"],
  expires_in: 300,
  enrolment_required: false,
};

const SESSION = {
  access_token: "access-1",
  token_type: "bearer",
  expires_in: 900,
  user_id: "user-1",
  email: "user@example.com",
  role: "admin",
  organization_id: "org-1",
  organization_name: "Org",
  session_id: "s-1",
  mfa_required: false,
};

describe("login union and MFA client (R09-02)", () => {
  const originalEnv = { ...process.env };

  beforeEach(() => {
    process.env = { ...originalEnv };
    process.env.NEXT_PUBLIC_AUTH_PROVIDER = "app";
    process.env.NEXT_PUBLIC_AUTH_LOGIN_URL = "http://api.test/login";
    process.env.NEXT_PUBLIC_AUTH_LOCAL_FALLBACK = "false";
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    process.env = { ...originalEnv };
  });

  it("returns an MFA challenge without a session", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async () => json(CHALLENGE)),
    );
    const outcome = await startLogin({
      email: "user@example.com",
      password: "password123",
    });
    expect(outcome).toEqual({
      kind: "mfa",
      challenge: {
        challengeToken: "challenge-1",
        methods: ["totp", "recovery_code"],
        expiresIn: 300,
        enrolmentRequired: false,
        email: "user@example.com",
      },
    });
    await expect(
      startLoginSession({ email: "user@example.com", password: "password123" }),
    ).rejects.toMatchObject({ kind: "mfa_required" });
  });

  it("defaults methods and carries the enrolment flag", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        json({
          mfa_required: true,
          challenge_token: "t",
          enrolment_required: true,
        }),
      ),
    );
    const outcome = await startLogin({
      email: "user@example.com",
      password: "password123",
    });
    expect(outcome.kind === "mfa" && outcome.challenge).toMatchObject({
      methods: ["totp", "recovery_code"],
      expiresIn: 0,
      enrolmentRequired: true,
    });
  });

  it("returns the session and the grace-period due date", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          json({ ...SESSION, mfa_enrolment_due_at: "2026-12-05T00:00:00Z" }),
        ),
    );
    const outcome = await startLogin({
      email: "user@example.com",
      password: "password123",
    });
    expect(outcome).toMatchObject({
      kind: "session",
      session: { userId: "user-1", accessToken: "access-1", role: "admin" },
      mfaEnrolmentDueAt: "2026-12-05T00:00:00Z",
    });
    expect(sessionFromMfaResponse(SESSION, "x@example.com").email).toBe(
      "user@example.com",
    );
  });

  it("sends the MFA requests with the right bodies and headers", async () => {
    const fetchMock = vi.fn().mockImplementation(async () => json({}));
    vi.stubGlobal("fetch", fetchMock);
    await getMfaStatus();
    await startTotpEnrolment("pw");
    await confirmTotpEnrolment("123 456");
    await requestStepUp({ code: "12 34 56" });
    await requestStepUp({ recoveryCode: " abcde-fghjk " });
    await regenerateRecoveryCodes("tok-1");
    await disableTotp(null);
    await verifyMfaChallenge("c-1", { code: "123456" });
    await startLoginEnrolment("c-2");
    await confirmLoginEnrolment("c-2", "654321");
    await resetTeamMemberMfa("m/1", " lost phone ");

    const calls = fetchMock.mock.calls.map(([url, init]) => ({
      url: String(url),
      method: (init as RequestInit).method,
      body: (init as RequestInit).body
        ? JSON.parse(String((init as RequestInit).body))
        : null,
      stepUp: new Headers((init as RequestInit).headers).get("X-Rudix-Step-Up"),
    }));
    expect(calls[0]).toMatchObject({ method: "GET" });
    expect(calls[0].url).toContain("/auth/mfa/status");
    expect(calls[1].body).toEqual({ password: "pw" });
    expect(calls[2].body).toEqual({ code: "123456" });
    expect(calls[3].body).toEqual({ code: "123456" });
    expect(calls[4].body).toEqual({ recovery_code: "abcde-fghjk" });
    expect(calls[5]).toMatchObject({ method: "POST", stepUp: "tok-1" });
    expect(calls[6]).toMatchObject({ method: "DELETE", stepUp: null });
    expect(calls[7].body).toEqual({ challenge_token: "c-1", code: "123456" });
    expect(calls[8].body).toEqual({ challenge_token: "c-2" });
    expect(calls[9].body).toEqual({ challenge_token: "c-2", code: "654321" });
    expect(calls[10].url).toContain("/team/members/m%2F1/mfa/reset");
    expect(calls[10].body).toEqual({ reason: "lost phone" });
    expect(stepUpHeaders(null)).toEqual({});
  });

  it("builds the recovery codes file", async () => {
    const text = await recoveryCodesFile(["a", "b"]).text();
    expect(text).toContain("a\nb");
  });
});
