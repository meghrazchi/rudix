import { createHmac } from "node:crypto";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";

import { expect, test, type APIRequestContext } from "@playwright/test";

// MFA against the real integration stack (0.9.0, R09-02): an invited member
// enrols a TOTP factor through the API, then signs in through the UI with a
// recovery code; the same code is refused the second time. Turning on an
// organisation's mfa_required policy needs an enrolled admin and a step-up,
// so the policy path stays with the backend tests and e2e/mfa.spec.ts (the
// CI admin account is never enrolled). Runs in CI only: needs
// RUDIX_E2E_INTEGRATION=1, RUDIX_E2E_EMAIL, RUDIX_E2E_PASSWORD (an owner or
// admin), and RUDIX_E2E_EMAIL_CAPTURE_DIR.

const API_URL = process.env.RUDIX_E2E_API_URL ?? "http://127.0.0.1:8000/api/v1";
const CAPTURE_DIR = process.env.RUDIX_E2E_EMAIL_CAPTURE_DIR ?? "";
const PASSWORD = "integration-mfa-pass-1";

function base32Decode(input: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const char of input.replace(/=+$/, "").toUpperCase()) {
    bits += alphabet.indexOf(char).toString(2).padStart(5, "0");
  }
  const bytes: number[] = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) {
    bytes.push(Number.parseInt(bits.slice(i, i + 8), 2));
  }
  return Buffer.from(bytes);
}

/** RFC 6238 TOTP (SHA-1, 6 digits, 30 s), the parameters Rudix uses. */
function totp(secret: string, at = Date.now()): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(at / 1000 / 30)));
  const digest = createHmac("sha1", base32Decode(secret))
    .update(counter)
    .digest();
  const offset = digest[digest.length - 1] & 0x0f;
  const binary = digest.readUInt32BE(offset) & 0x7fffffff;
  return String(binary % 1_000_000).padStart(6, "0");
}

function inviteLink(address: string): string | null {
  for (const name of readdirSync(CAPTURE_DIR).sort().reverse()) {
    if (!name.endsWith(".json")) continue;
    const mail = JSON.parse(readFileSync(path.join(CAPTURE_DIR, name), "utf8"));
    if (String(mail.to).toLowerCase() !== address.toLowerCase()) continue;
    const match = String(mail.html).match(
      /https?:\/\/[^"\s]+\/accept-invite#token=([A-Za-z0-9_-]+)/,
    );
    if (match) return match[1];
  }
  return null;
}

async function login(
  request: APIRequestContext,
  email: string | undefined,
  password: string | undefined,
): Promise<string> {
  const response = await request.post(`${API_URL}/auth/login`, {
    data: { email, password },
  });
  expect(response.status()).toBe(200);
  const body = await response.json();
  expect(body.mfa_required).toBe(false);
  return body.access_token as string;
}

test.describe("multi-factor authentication (integration)", () => {
  test.skip(
    process.env.RUDIX_E2E_INTEGRATION !== "1" || !CAPTURE_DIR,
    "Set RUDIX_E2E_INTEGRATION=1 and RUDIX_E2E_EMAIL_CAPTURE_DIR.",
  );

  test("enrol, sign in with a recovery code once", async ({
    page,
    request,
  }) => {
    const member = `mfa-${Date.now()}@example.com`;
    const admin = await login(
      request,
      process.env.RUDIX_E2E_EMAIL,
      process.env.RUDIX_E2E_PASSWORD,
    );
    const invite = await request.post(`${API_URL}/team/members/invite`, {
      headers: { Authorization: `Bearer ${admin}` },
      data: { email: member, role: "member", name: "MFA Member" },
    });
    expect(invite.status()).toBe(201);
    let token: string | null = null;
    await expect
      .poll(() => (token = inviteLink(member)), { timeout: 60_000 })
      .not.toBeNull();
    const accepted = await request.post(`${API_URL}/team/invitations/accept`, {
      data: { token, password: PASSWORD },
    });
    expect(accepted.status()).toBe(200);

    const access = await login(request, member, PASSWORD);
    const headers = { Authorization: `Bearer ${access}` };
    const enroll = await request.post(`${API_URL}/auth/mfa/totp/enroll`, {
      headers,
      data: { password: PASSWORD },
    });
    expect(enroll.status()).toBe(200);
    const { secret } = await enroll.json();
    const confirm = await request.post(`${API_URL}/auth/mfa/totp/confirm`, {
      headers,
      data: { code: totp(secret) },
    });
    expect(confirm.status()).toBe(200);
    const [recoveryCode] = (await confirm.json()).recovery_codes as string[];

    for (const expected of ["ok", "refused"] as const) {
      await page.goto("/en/login?next=%2Fdashboard");
      await page.getByLabel("Email").fill(member);
      await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
      await page.getByRole("button", { name: "Sign in" }).click();
      await page
        .getByRole("button", { name: "Use a recovery code instead" })
        .click();
      await page.getByLabel("Recovery code").fill(recoveryCode);
      await page.getByRole("button", { name: "Verify" }).click();
      if (expected === "ok") {
        // `/dashboard` is the former home: signing in opens the chat instead.
        await expect(page).toHaveURL(/\/chat/, { timeout: 30_000 });
        await page.context().clearCookies();
      } else {
        await expect(page.getByText("That code did not work.")).toBeVisible();
      }
    }
  });
});
