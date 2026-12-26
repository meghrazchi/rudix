import { expect, test, type Page, type Route } from "@playwright/test";

import { ADMIN_PERMISSIONS, OWNER_PERMISSIONS } from "./support/permissions";

import { mockCorsHeaders } from "./support/mock-cors";

// R11-11: organization model keys through the UI, against a mocked API. The key never leaves
// the browser except in the PUT body, and no response carries it.

const SESSION_STORAGE_KEY = "rudix.session.v1";
const ORG_ID = "c8ae2f17-c58e-499e-88bf-e6b0a8648c21";
const SECRET = "sk-e2e-SECRETVALUE1234567890";

function session(role: "owner" | "admin") {
  return {
    userId: "e2e-user",
    email: "owner@example.com",
    role,
    organizationId: ORG_ID,
    organizationName: "Rudix E2E Org",
    accessToken: "e2e-access-token",
    refreshToken: "e2e-refresh-token",
  };
}

async function seedSession(page: Page, role: "owner" | "admin") {
  await page.addInitScript(
    ({ key, payload }) => {
      window.localStorage.setItem(key, JSON.stringify(payload));
    },
    { key: SESSION_STORAGE_KEY, payload: session(role) },
  );
}

async function json(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    status,
    headers: {
      "content-type": "application/json",
      ...mockCorsHeaders(route.request()),
    },
    body: JSON.stringify(body),
  });
}

const SUMMARY = {
  provider: "openai",
  label: "Production",
  last4: "7890",
  status: "active",
  base_url: null,
  last_verified_at: "2026-12-01T10:00:00Z",
  last_used_at: null,
  last_error_code: null,
  version: 1,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
};

type State = {
  items: Array<Record<string, unknown>>;
  ownKeysOnly: boolean;
  puts: Array<{ reauth: string | null; body: Record<string, unknown> }>;
  listRequests: number;
};

async function installMocks(page: Page, state: State, role: "owner" | "admin") {
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const method = request.method();
    const path = new URL(request.url()).pathname.replace(/^\/api\/v1/, "");
    if (method === "OPTIONS") {
      await route.fulfill({ status: 200, headers: mockCorsHeaders(request) });
      return;
    }
    if (path === "/notifications/unread-count") {
      return json(route, { unread_count: 0 });
    }
    if (path === "/notifications") {
      return json(route, {
        items: [],
        total: 0,
        limit: 20,
        offset: 0,
        unread_count: 0,
      });
    }
    if (path === "/auth/effective-permissions") {
      return json(route, {
        permissions: role === "owner" ? OWNER_PERMISSIONS : ADMIN_PERMISSIONS,
      });
    }
    if (path === "/model-credentials" && method === "GET") {
      state.listRequests += 1;
      return json(route, {
        items: state.items,
        own_keys_only: state.ownKeysOnly,
        platform_key_fallback_enabled: true,
      });
    }
    if (path === "/auth/reauthenticate") {
      const password = JSON.parse(request.postData() ?? "{}").password;
      if (password === "wrong") {
        return json(
          route,
          { detail: { code: "invalid_password", message: "Invalid password" } },
          401,
        );
      }
      return json(route, { reauth_token: "e2e-reauth", expires_in: 300 });
    }
    if (path === "/model-credentials/openai" && method === "PUT") {
      const reauth = request.headers()["x-rudix-reauth"] ?? null;
      const body = JSON.parse(request.postData() ?? "{}");
      if (!reauth) {
        return json(
          route,
          {
            detail: {
              code: "reauth_required",
              message: "Confirm your password to continue.",
            },
          },
          403,
        );
      }
      state.puts.push({ reauth, body });
      state.items = [SUMMARY];
      return json(route, { outcome: "set", credential: SUMMARY });
    }
    if (path === "/model-credentials/openai/verify") {
      return json(route, {
        verified: false,
        reason: "insufficient_quota",
        credential: SUMMARY,
      });
    }
    if (path === "/model-credentials/policy") {
      state.ownKeysOnly = JSON.parse(request.postData() ?? "{}").own_keys_only;
      return json(route, {
        own_keys_only: state.ownKeysOnly,
        platform_key_fallback_enabled: true,
      });
    }
    return json(route, { detail: "not mocked" }, 404);
  });
}

function freshState(): State {
  return { items: [], ownKeysOnly: false, puts: [], listRequests: 0 };
}

test.describe("organization model keys", () => {
  test("an owner sets a key, verifies it, and turns on own keys only", async ({
    page,
  }) => {
    const state = freshState();
    await seedSession(page, "owner");
    await installMocks(page, state, "owner");
    await page.goto("/admin/model-keys");

    const row = page.getByRole("row", { name: /OpenAI/ });
    await row.getByRole("button", { name: "Add key" }).click();
    const dialog = page.getByRole("dialog", { name: "Add OpenAI key" });
    const keyInput = dialog.getByLabel(/^API key/);
    await expect(keyInput).toHaveAttribute("type", "password");
    await keyInput.fill(SECRET);
    await dialog.getByLabel(/^Label/).fill("Production");
    await dialog.getByRole("button", { name: "Check and save" }).click();

    // The first PUT is refused for re-authentication; the password step retries it once.
    const reauth = page.getByRole("dialog", { name: "Confirm your password" });
    // A wrong password shows the error and keeps the owner on the page.
    await reauth.getByLabel(/^Password/).fill("wrong");
    await reauth.getByRole("button", { name: "Confirm" }).click();
    await expect(
      // adminModelKeys.reauth.errors.invalid
      reauth.getByText("That password is not correct.", { exact: true }),
    ).toBeVisible();
    await expect(page).toHaveURL(/\/admin\/ai\/models\?tab=keys/);
    await reauth.getByLabel(/^Password/).fill("correct horse");
    await reauth.getByRole("button", { name: "Confirm" }).click();

    await expect(row.getByText("••••7890")).toBeVisible();
    expect(state.puts).toHaveLength(1);
    expect(state.puts[0].reauth).toBe("e2e-reauth");
    expect(state.puts[0].body.api_key).toBe(SECRET);
    // Write-only: the secret is nowhere on the page after saving.
    await expect(page.locator("body")).not.toContainText(SECRET);

    await row.getByRole("button", { name: "Actions for OpenAI" }).click();
    await page.getByRole("button", { name: "Check key" }).click();
    await expect(
      page.getByText("The key works but its account has no quota left."),
    ).toBeVisible();

    const toggle = page.getByRole("switch", { name: "Use only our own keys" });
    await toggle.click();
    // It can stop features for everyone, so it asks first.
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Use only our keys" })
      .click();
    await expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(state.ownKeysOnly).toBe(true);
  });

  test("an admin is refused and no key request is made", async ({ page }) => {
    const state = freshState();
    await seedSession(page, "admin");
    await installMocks(page, state, "admin");
    await page.goto("/admin/model-keys");

    // The page opens on a tab the admin may use; the Keys tab is not offered.
    await expect(
      page.getByRole("heading", { level: 1, name: "Models" }),
    ).toBeVisible();
    await expect(page.getByRole("tab").first()).toBeVisible();
    await expect(page.getByRole("tab", { name: "Keys" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Add key" })).toHaveCount(0);
    expect(state.listRequests).toBe(0);
  });
});
