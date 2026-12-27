import { expect, test } from "@playwright/test";

import {
  installProtectBackend,
  seedProtectSession,
} from "./support/protect-backend";

// R19-12: issue triage, policy creation, and findings, against a mocked API.

test.beforeEach(async ({ page }) => {
  await seedProtectSession(page);
});

test("triages an issue from the list to a closed state", async ({ page }) => {
  const backend = await installProtectBackend(page);
  await page.goto("/protect/issues");
  await page
    .getByRole("button", { name: "Sensitive content shared by link" })
    .click();

  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Test Person")).toBeVisible();
  await expect(dialog.getByText("Which prices do we offer?")).toHaveCount(0);
  await dialog.getByRole("button", { name: "Show text" }).click();
  await expect(dialog.getByText("Which prices do we offer?")).toBeVisible();

  await dialog.getByLabel("New note").fill("Link was meant for a partner");
  await dialog.getByRole("button", { name: "Add note" }).click();
  await expect(dialog.getByText("Link was meant for a partner")).toBeVisible();

  await dialog.getByLabel("Assignee").selectOption({ label: "Me" });
  await dialog.getByLabel("Status").selectOption("false_positive");
  await dialog.getByLabel("Reason for closing").fill("Agreed with partner");
  await dialog.getByRole("button", { name: "Save reason" }).click();
  await expect
    .poll(() => backend.issues[0].resolution_note)
    .toBe("Agreed with partner");

  await dialog.getByRole("button", { name: "Next" }).click();
  await expect(
    page.getByRole("heading", { name: "Sensitive content sent to a channel" }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  // The list holds open issues only.
  await expect(
    page.getByRole("button", { name: "Sensitive content shared by link" }),
  ).toHaveCount(0);

  const reads = backend.requests.filter(
    (call) => call.method === "GET" && call.path.endsWith("/issues/issue-1"),
  );
  // One for opening, one after the note: each read is an audit entry.
  expect(reads).toHaveLength(2);
});

test("creates a policy after correcting a threshold", async ({ page }) => {
  const backend = await installProtectBackend(page);
  await page.goto("/protect/policies");
  await page.getByRole("button", { name: "New policy" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill("Slow down deletions");
  await dialog.getByText("More settings").click();
  await dialog.getByLabel("Allowed changes").fill("0");
  await dialog.getByLabel("Action").selectOption("require_approval");
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(
    dialog.getByText("Enter a whole number within the limits"),
  ).toBeVisible();

  await dialog.getByLabel("Allowed changes").fill("5");
  await expect(
    dialog.getByText(/more than 5 delete or overwrite calls within 30 minutes/),
  ).toBeVisible();
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByText("Slow down deletions")).toBeVisible();
  expect(
    backend.requests.find(
      (call) => call.method === "POST" && call.path.endsWith("/policies"),
    )?.body,
  ).toMatchObject({
    detector: "mass_destructive_writes",
    action: "require_approval",
    thresholds: { max_operations: 5 },
  });
});

test("filters findings and accepts one", async ({ page }) => {
  const backend = await installProtectBackend(page);
  await page.goto("/protect/findings");
  await expect(page.getByText("Meeting notes.docx")).toBeVisible();
  await page.getByLabel("Sharing").selectOption("widely");
  await expect(page.getByText("Meeting notes.docx")).toHaveCount(0);
  await expect(page.getByText("Supplier contract.pdf")).toBeVisible();
  await page.getByRole("button", { name: "Accept" }).click();
  // Accepted findings leave the list of open ones.
  await expect(page.getByText("Nothing matches")).toBeVisible();
  expect(
    backend.requests.find((call) => call.method === "PATCH")?.body,
  ).toEqual({ status: "accepted" });
});

test("a reader sees issues but no actions, text, or menu for others", async ({
  page,
}) => {
  await installProtectBackend(page, ["ai_security:view"]);
  await page.goto("/protect/issues/issue-1");
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Test Person")).toBeVisible();
  await expect(dialog.getByLabel("Status")).toHaveCount(0);
  await expect(dialog.getByRole("button", { name: "Show text" })).toHaveCount(
    0,
  );
});

test("the area is closed without its permission", async ({ page }) => {
  await installProtectBackend(page, ["documents:view"]);
  await page.goto("/protect");
  // Like every closed page: the guard sends the person to /forbidden.
  await expect(page).toHaveURL(/\/forbidden$/, { timeout: 30_000 });

  // Its menu group is open on this page and lists the neighbours only.
  await page.goto("/admin/security/policy");
  await expect(
    page.locator('nav a[href="/admin/security/policy"][aria-current="page"]'),
  ).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("link", { name: "AI Protect" })).toHaveCount(0);
});

test("a member closes the monitoring notice for good", async ({ page }) => {
  await installProtectBackend(page, ["documents:view"]);
  await page.goto("/dashboard");
  const notice = page.getByTestId("monitoring-notice");
  await expect(notice).toBeVisible();
  await notice.getByRole("button", { name: "Got it" }).click();
  await expect(notice).toHaveCount(0);
  await page.reload();
  await expect(page.locator("main").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  await expect(notice).toHaveCount(0);
});
