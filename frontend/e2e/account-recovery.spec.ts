import { expect, test } from "@playwright/test";

import { AccountBackend, INVITE_TOKEN } from "./fixtures/account-backend";

// Runs on the route-gate dev server (playwright.config.ts GATE_SPECS): no dev
// session fallback, refresh URL configured, so sessions come back only
// through the refresh endpoint.
const HINT_COOKIE = "rudix_session_hint";

// 0.9.0 (R09-01): an invited user accepts, verifies, signs in, resets the
// password, and the old session is rejected. Runs against a stateful mocked
// backend (e2e/fixtures/account-backend.ts); e2e-integration/ runs the same
// flow against the real stack.

const EMAIL = "invited.person@example.com";
const FIRST_PASSWORD = "first-password-1";
const NEW_PASSWORD = "second-password-2";

test("invited user: accept, verify, sign in, reset, old session rejected", async ({
  page,
  baseURL,
}) => {
  test.setTimeout(120_000);
  const backend = new AccountBackend(baseURL!, EMAIL);
  await backend.install(page);

  // 1. Accept the invitation and set a password.
  await page.goto(`/en/accept-invite?token=${INVITE_TOKEN}`);
  await page.getByPlaceholder("Min 8 characters").fill(FIRST_PASSWORD);
  await page.getByPlaceholder("Repeat password").fill(FIRST_PASSWORD);
  await page.getByRole("button", { name: "Accept & set password" }).click();
  // The automatic sign-in is refused until the address is confirmed.
  await expect(page.getByRole("heading", { name: "You’re in!" })).toBeVisible();

  // 2. Sign-in asks for verification and sends a new link.
  await page.goto("/en/login");
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password", { exact: true }).fill(FIRST_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page
    .getByRole("button", { name: "Send a new confirmation link" })
    .click();
  await expect(
    page.getByText("If the address needs confirming, a new link"),
  ).toBeVisible();

  // 3. Open the verification link from the outbox.
  const verifyLink = backend.lastLink();
  expect(verifyLink).toContain("/en/verify-email#token=");
  await page.goto(verifyLink);
  await expect(
    page.getByRole("heading", { name: "Email address confirmed" }),
  ).toBeVisible();
  expect(page.url()).not.toContain("#token=");

  // 4. Sign in. The real API sets the HttpOnly hint cookie on sign-in; the
  // mock cannot set a cookie for the frontend host, so the test adds it.
  await page
    .context()
    .addCookies([
      { name: HINT_COOKIE, value: "1", url: baseURL!, httpOnly: true },
    ]);
  await page.goto("/en/login?next=%2Fchat");
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password", { exact: true }).fill(FIRST_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  const nav = page.getByRole("navigation", { name: "Main navigation" });
  await expect(
    nav.getByRole("link", { name: "Chat", exact: true }),
  ).toBeVisible({
    timeout: 30_000,
  });
  const oldAccessToken = backend.lastAccessToken;
  expect(oldAccessToken).not.toBeNull();

  // 5. Forgot password, then reset through the emailed link.
  await page.goto("/en/forgot-password");
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByRole("button", { name: "Send reset link" }).click();
  await expect(
    page.getByRole("heading", { name: "Check your inbox" }),
  ).toBeVisible();
  const resetLink = backend.lastLink();
  expect(resetLink).toContain("/en/reset-password#token=");
  await page.goto(resetLink);
  await page.getByLabel("New password", { exact: true }).fill(NEW_PASSWORD);
  await page.getByLabel("Confirm new password").fill(NEW_PASSWORD);
  await page.getByRole("button", { name: "Set new password" }).click();
  await expect(
    page.getByRole("heading", { name: "Password changed" }),
  ).toBeVisible();
  expect(page.url()).not.toContain("#token=");

  // The link works once (leave the page first: same-path hash changes do
  // not reload it).
  await page.goto("/en/forgot-password");
  await page.goto(resetLink);
  await page
    .getByLabel("New password", { exact: true })
    .fill("third-password-3");
  await page.getByLabel("Confirm new password").fill("third-password-3");
  await page.getByRole("button", { name: "Set new password" }).click();
  await expect(
    page.getByRole("heading", { name: "This link no longer works" }),
  ).toBeVisible();

  // 6. The old session is rejected: an API call with the old access token
  // and the refresh both answer 401, and the app sends the user to sign in.
  const oldTokenStatus = await page.evaluate(async (token) => {
    const response = await fetch(
      "http://localhost:8000/api/v1/auth/effective-permissions",
      { headers: { Authorization: `Bearer ${token}` } },
    );
    return response.status;
  }, oldAccessToken);
  expect(oldTokenStatus).toBe(401);
  await page.goto("/chat");
  await expect(page).toHaveURL(/\/login/, { timeout: 30_000 });
  expect(backend.statusesFor("/auth/token/refresh")).toContain(401);

  // The new password works.
  await page.goto("/en/login?next=%2Fchat");
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password", { exact: true }).fill(NEW_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(
    nav.getByRole("link", { name: "Chat", exact: true }),
  ).toBeVisible({
    timeout: 30_000,
  });
});
