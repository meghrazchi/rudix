import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";

import { expect, test, type APIRequestContext } from "@playwright/test";

// Account recovery against the real integration stack (0.9.0, R09-01): an
// admin invites a new person, who accepts, signs in, resets the password,
// and the old session is rejected. Mail comes from the backend's capture
// provider (EMAIL_PROVIDER=capture, development/test only), which writes one
// JSON file per message into EMAIL_CAPTURE_DIR; this suite reads the same
// directory. Runs in CI only: needs RUDIX_E2E_INTEGRATION=1,
// RUDIX_E2E_EMAIL, RUDIX_E2E_PASSWORD (an owner or admin), and
// RUDIX_E2E_EMAIL_CAPTURE_DIR.

const API_URL = process.env.RUDIX_E2E_API_URL ?? "http://127.0.0.1:8000/api/v1";
const CAPTURE_DIR = process.env.RUDIX_E2E_EMAIL_CAPTURE_DIR ?? "";
const FIRST_PASSWORD = "integration-first-pass-1";
const NEW_PASSWORD = "integration-second-pass-2";

type CapturedMail = { to: string; subject: string; html: string };

function mailsTo(address: string): CapturedMail[] {
  return readdirSync(CAPTURE_DIR)
    .filter((name) => name.endsWith(".json"))
    .sort()
    .map(
      (name) =>
        JSON.parse(
          readFileSync(path.join(CAPTURE_DIR, name), "utf8"),
        ) as CapturedMail,
    )
    .filter((mail) => mail.to.toLowerCase() === address.toLowerCase());
}

async function waitForLink(address: string, pattern: RegExp): Promise<string> {
  let link: string | null = null;
  await expect
    .poll(
      () => {
        for (const mail of mailsTo(address).reverse()) {
          const match = mail.html.match(pattern);
          if (match) {
            link = match[0].replace(/&amp;/g, "&");
            return true;
          }
        }
        return false;
      },
      { timeout: 60_000, intervals: [1_000] },
    )
    .toBe(true);
  return link!;
}

async function adminToken(request: APIRequestContext): Promise<string> {
  const response = await request.post(`${API_URL}/auth/login`, {
    data: {
      email: process.env.RUDIX_E2E_EMAIL,
      password: process.env.RUDIX_E2E_PASSWORD,
    },
  });
  expect(response.status()).toBe(200);
  return (await response.json()).access_token as string;
}

test.describe("account recovery (integration)", () => {
  test.skip(
    process.env.RUDIX_E2E_INTEGRATION !== "1" || !CAPTURE_DIR,
    "Set RUDIX_E2E_INTEGRATION=1 and RUDIX_E2E_EMAIL_CAPTURE_DIR.",
  );

  test("invite, accept, sign in, reset, old session rejected", async ({
    page,
    request,
  }) => {
    const invited = `invited-${Date.now()}@example.com`;
    const token = await adminToken(request);
    const invite = await request.post(`${API_URL}/team/members/invite`, {
      headers: { Authorization: `Bearer ${token}` },
      data: { email: invited, role: "member", name: "Integration Invitee" },
    });
    expect(invite.status()).toBe(201);

    const acceptLink = await waitForLink(
      invited,
      /https?:\/\/[^"\s]+\/accept-invite#token=[A-Za-z0-9_-]+/,
    );
    // The token is in the fragment, so it never reaches a server log.
    const acceptUrl = new URL(acceptLink);
    await page.goto(acceptUrl.pathname + acceptUrl.hash);
    await page.getByPlaceholder("Min 8 characters").fill(FIRST_PASSWORD);
    await page.getByPlaceholder("Repeat password").fill(FIRST_PASSWORD);
    await page.getByRole("button", { name: "Accept & set password" }).click();
    await expect(page).toHaveURL(/\/chat/, { timeout: 30_000 });

    const login = await request.post(`${API_URL}/auth/login`, {
      data: { email: invited, password: FIRST_PASSWORD },
    });
    expect(login.status()).toBe(200);
    const oldAccess = (await login.json()).access_token as string;

    await page.goto("/en/forgot-password");
    await page.getByLabel("Email").fill(invited);
    await page.getByRole("button", { name: "Send reset link" }).click();
    await expect(
      page.getByRole("heading", { name: "Check your inbox" }),
    ).toBeVisible();
    const resetLink = await waitForLink(
      invited,
      /https?:\/\/[^"\s]+\/reset-password#token=[A-Za-z0-9_-]+/,
    );
    const resetUrl = new URL(resetLink);
    await page.goto(resetUrl.pathname + resetUrl.hash);
    await page.getByLabel("New password", { exact: true }).fill(NEW_PASSWORD);
    await page.getByLabel("Confirm new password").fill(NEW_PASSWORD);
    await page.getByRole("button", { name: "Set new password" }).click();
    await expect(
      page.getByRole("heading", { name: "Password changed" }),
    ).toBeVisible();

    const oldSession = await request.get(`${API_URL}/auth/session`, {
      headers: { Authorization: `Bearer ${oldAccess}` },
    });
    expect(oldSession.status()).toBe(401);
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/login/, { timeout: 30_000 });

    const fresh = await request.post(`${API_URL}/auth/login`, {
      data: { email: invited, password: NEW_PASSWORD },
    });
    expect(fresh.status()).toBe(200);
  });
});
