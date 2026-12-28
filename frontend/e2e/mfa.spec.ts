import { expect, test, type Page } from "@playwright/test";

import { MfaBackend, VALID_TOTP_CODE } from "./fixtures/mfa-backend";

// Runs on the route-gate dev server (playwright.config.ts GATE_SPECS), like
// account-recovery: no dev session fallback, sessions come back through the
// refresh endpoint. 0.9.0 (R09-02): an organisation with mfa_required blocks
// a member without a factor at sign-in; the member enrols, sees recovery
// codes once, signs out, signs in with a recovery code, and the same code is
// refused the second time. e2e-integration/mfa.spec.ts runs it for real.

const HINT_COOKIE = "rudix_session_hint";
const EMAIL = "mfa.member@example.com";
const PASSWORD = "member-password-1";

// A client-side redirect still in flight can abort a navigation; retry once.
async function gotoSettled(page: Page, url: string): Promise<void> {
  try {
    await page.goto(url);
  } catch (error) {
    if (!String(error).includes("ERR_ABORTED")) throw error;
    await page.waitForLoadState("load");
    await page.goto(url);
  }
}

async function signIn(page: Page): Promise<void> {
  await page.goto("/en/login?next=%2Fchat");
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
}

test("mfa_required org: enrol at sign-in, recovery code works once", async ({
  page,
  baseURL,
}) => {
  test.setTimeout(120_000);
  const backend = new MfaBackend(EMAIL, PASSWORD);
  await backend.install(page);
  // The real API sets the HttpOnly hint cookie on sign-in; the mock cannot set
  // a cookie for the frontend host, so the test adds it.
  await page
    .context()
    .addCookies([
      { name: HINT_COOKIE, value: "1", url: baseURL!, httpOnly: true },
    ]);

  // 1. The password is right, but the organisation requires MFA: no session.
  await signIn(page);
  await expect(
    page.getByRole("heading", { name: "Set up two-step verification" }),
  ).toBeVisible();
  expect(backend.statusesFor("/auth/mfa/verify")).toEqual([]);

  // 2. Enrol: setup key, a wrong code, then the right one.
  await page.getByRole("button", { name: "Start setup" }).click();
  await expect(page.getByTestId("mfa-secret")).toBeVisible();
  await expect(
    page.getByRole("img", { name: "QR code for your authenticator app" }),
  ).toBeVisible();
  const codeInput = page.getByLabel("Code from your app");
  await expect(codeInput).toHaveAttribute("autocomplete", "one-time-code");
  await codeInput.fill("000000");
  await page.getByRole("button", { name: "Confirm and continue" }).click();
  await expect(page.getByText("That code did not work.")).toBeVisible();
  await codeInput.fill(VALID_TOTP_CODE);
  await page.getByRole("button", { name: "Confirm and continue" }).click();

  // 3. Recovery codes are shown once; continuing opens the app.
  const codes = page.getByTestId("mfa-recovery-code");
  await expect(codes).toHaveCount(10);
  const recoveryCode = (await codes.first().textContent())!.trim();
  await page.getByRole("button", { name: "I saved my codes" }).click();
  const nav = page.getByRole("navigation", { name: "Main navigation" });
  await expect(
    nav.getByRole("link", { name: "Chat", exact: true }),
  ).toBeVisible({
    timeout: 30_000,
  });

  // 4. Sign out (the server revokes the session).
  backend.signOut();
  await gotoSettled(page, "/chat");
  await expect(page).toHaveURL(/\/login/, { timeout: 30_000 });

  // 5. Sign in with the recovery code.
  await page
    .context()
    .addCookies([
      { name: HINT_COOKIE, value: "1", url: baseURL!, httpOnly: true },
    ]);
  await signIn(page);
  await expect(
    page.getByRole("heading", { name: "Two-step verification" }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Use a recovery code instead" })
    .click();
  await page.getByLabel("Recovery code").fill(recoveryCode);
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(
    nav.getByRole("link", { name: "Chat", exact: true }),
  ).toBeVisible({
    timeout: 30_000,
  });

  // 6. The same recovery code is refused the second time.
  backend.signOut();
  await gotoSettled(page, "/chat");
  await expect(page).toHaveURL(/\/login/, { timeout: 30_000 });
  await signIn(page);
  await page
    .getByRole("button", { name: "Use a recovery code instead" })
    .click();
  await page.getByLabel("Recovery code").fill(recoveryCode);
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByText("That code did not work.")).toBeVisible();
  expect(backend.statusesFor("/auth/mfa/verify")).toEqual([200, 400]);
});
