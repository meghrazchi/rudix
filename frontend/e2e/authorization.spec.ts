import { expect, test, type Page, type Route } from "@playwright/test";

// ── Constants ─────────────────────────────────────────────────────────────────

const SESSION_STORAGE_KEY = "rudix.session.v1";
const ORG_ID = "c8ae2f17-c58e-499e-88bf-e6b0a8648c21";

// ── Session fixtures ──────────────────────────────────────────────────────────

type TestSession = {
  userId: string;
  email: string;
  role: "owner" | "admin" | "member" | "viewer";
  organizationId: string;
  organizationName: string;
  accessToken: string;
  refreshToken: string;
};

const adminSession: TestSession = {
  userId: "e2e-admin-1",
  email: "admin@example.com",
  role: "admin",
  organizationId: ORG_ID,
  organizationName: "Rudix E2E Org",
  accessToken: "e2e-admin-token",
  refreshToken: "e2e-admin-refresh",
};

const memberSession: TestSession = {
  userId: "e2e-member-1",
  email: "member@example.com",
  role: "member",
  organizationId: ORG_ID,
  organizationName: "Rudix E2E Org",
  accessToken: "e2e-member-token",
  refreshToken: "e2e-member-refresh",
};

const viewerSession: TestSession = {
  userId: "e2e-viewer-1",
  email: "viewer@example.com",
  role: "viewer",
  organizationId: ORG_ID,
  organizationName: "Rudix E2E Org",
  accessToken: "e2e-viewer-token",
  refreshToken: "e2e-viewer-refresh",
};

// ── API helpers ───────────────────────────────────────────────────────────────

async function fulfillJson(
  route: Route,
  body: unknown,
  status = 200,
): Promise<void> {
  await route.fulfill({
    status,
    headers: {
      "content-type": "application/json",
      "access-control-allow-origin": "*",
      "access-control-allow-headers": "*",
      "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
    },
    body: JSON.stringify(body),
  });
}

async function installBaseApiMocks(page: Page): Promise<void> {
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const requestUrl = new URL(request.url());
    const path = requestUrl.pathname.replace(/^\/api\/v1/, "");

    if (request.method() === "OPTIONS") {
      await route.fulfill({
        status: 200,
        headers: {
          "access-control-allow-origin": "*",
          "access-control-allow-headers": "*",
          "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
        },
      });
      return;
    }

    if (path === "/notifications/unread-count" && request.method() === "GET") {
      await fulfillJson(route, { unread_count: 0 });
      return;
    }

    await route.fallback();
  });
}

function injectSession(session: TestSession): string {
  // The app persists the session in localStorage (see src/lib/auth-session.ts).
  return `window.localStorage.setItem(
    "${SESSION_STORAGE_KEY}",
    JSON.stringify(${JSON.stringify(session)})
  );`;
}

// ── Effective permissions fixture ─────────────────────────────────────────────

const adminPermissions = [
  "documents:view",
  "documents:upload",
  "documents:delete",
  "documents:manage",
  "collections:view",
  "collections:create",
  "collections:manage",
  "collections:delete",
  "chat:use",
  "admin:access",
  "security_center:view",
  "security_center:configure",
  "roles:view",
  "team:view",
  "team:manage",
  "roles:manage",
];

const memberPermissions = [
  "documents:view",
  "documents:upload",
  "collections:view",
  "chat:use",
  "chat:use_collections",
];

const viewerPermissions = ["documents:view", "collections:view", "chat:use"];

// ── Tests ─────────────────────────────────────────────────────────────────────

// ── PermissionGate: admin can see all nav items ───────────────────────────────

test("admin sees admin nav items in sidebar", async ({ page }) => {
  await installBaseApiMocks(page);

  await page.route("**/api/v1/auth/effective-permissions", async (route) => {
    await fulfillJson(route, { permissions: adminPermissions });
  });

  await page.addInitScript(injectSession(adminSession));
  await page.goto("/chat");

  // The entry to the admin console is at the bottom of the sidebar.
  const adminLink = page.getByRole("link", { name: "Admin console" });
  await expect(adminLink).toBeVisible({ timeout: 5000 });
  await expect(adminLink).toHaveAttribute("href", "/admin");
});

// ── PermissionGate: member does not see admin nav ─────────────────────────────

test("member does not see admin section in sidebar", async ({ page }) => {
  await installBaseApiMocks(page);

  await page.route("**/api/v1/auth/effective-permissions", async (route) => {
    await fulfillJson(route, { permissions: memberPermissions });
  });

  await page.addInitScript(injectSession(memberSession));
  await page.goto("/chat");

  // The authenticated shell must be up before asserting absence.
  const primaryNav = page.getByRole("navigation", {
    name: "Main navigation",
  });
  await expect(
    primaryNav.getByRole("link", { name: "Chat", exact: true }),
  ).toBeVisible({ timeout: 10_000 });
  await expect(primaryNav.locator("a[href^='/admin']")).toHaveCount(0);
  // No navigation landmark anywhere on the page links into /admin.
  await expect(page.locator("nav a[href*='/admin']")).toHaveCount(0);

  await expect(page.getByRole("link", { name: "Admin console" })).toHaveCount(
    0,
  );
});

// ── Forbidden page: member cannot access /admin/permissions ───────────────────

test("member gets forbidden page at /admin/permissions", async ({ page }) => {
  await installBaseApiMocks(page);

  await page.route("**/api/v1/auth/effective-permissions", async (route) => {
    await fulfillJson(route, { permissions: memberPermissions });
  });

  await page.route("**/api/v1/admin/permissions/**", async (route) => {
    await fulfillJson(route, { detail: "Forbidden" }, 403);
  });

  await page.addInitScript(injectSession(memberSession));
  await page.goto("/admin/people/roles?tab=access");

  // Should show a forbidden/access-denied state (not crash)
  await expect(
    page.getByText(/forbidden|access denied|permission/i).first(),
  ).toBeVisible({
    timeout: 5000,
  });
});

// ── Admin permissions page renders conflicts tab ──────────────────────────────

test("admin can navigate to Conflicts tab on permissions page", async ({
  page,
}) => {
  await installBaseApiMocks(page);

  await page.route("**/api/v1/auth/effective-permissions", async (route) => {
    await fulfillJson(route, { permissions: adminPermissions });
  });

  await page.route("**/api/v1/admin/permissions/roles**", async (route) => {
    await fulfillJson(route, { roles: [], total: 0 });
  });

  await page.route("**/api/v1/admin/permissions/grants**", async (route) => {
    await fulfillJson(route, { items: [], total: 0, page: 1, page_size: 50 });
  });

  await page.route("**/api/v1/admin/permissions/denies**", async (route) => {
    await fulfillJson(route, { items: [], total: 0, page: 1, page_size: 50 });
  });

  await page.route("**/api/v1/admin/permissions/conflicts**", async (route) => {
    await fulfillJson(route, { items: [], total: 0, page: 1, page_size: 50 });
  });

  await page.addInitScript(injectSession(adminSession));
  await page.goto("/admin/people/roles?tab=access");

  const conflictsTab = page.getByRole("tab", { name: /conflicts/i });
  await expect(conflictsTab).toBeVisible({ timeout: 5000 });
  await conflictsTab.click();

  await expect(
    page.getByText(/no conflicts|0 conflicts|scan/i).first(),
  ).toBeVisible({ timeout: 5000 });
});

// ── Access checker ────────────────────────────────────────────────────────────

const CHECKED_PERSON = {
  user_id: "e2e-user-99",
  display_name: "Dana Weber",
  email: "dana@example.com",
  role: "member",
};

/** Opens the access checker, picks a person and asks for the answer. */
async function checkAccess(
  page: Page,
  answer: Record<string, unknown>,
): Promise<Array<Record<string, unknown>>> {
  const asked: Array<Record<string, unknown>> = [];
  await installBaseApiMocks(page);
  await page.route("**/api/v1/auth/effective-permissions", async (route) => {
    await fulfillJson(route, { permissions: adminPermissions });
  });
  await page.route("**/api/v1/admin/access-debugger/**", async (route) => {
    const request = route.request();
    if (request.method() === "POST") {
      asked.push(request.postDataJSON());
      await fulfillJson(route, {
        subject_user_id: CHECKED_PERSON.user_id,
        subject_display_name: CHECKED_PERSON.display_name,
        subject_email: CHECKED_PERSON.email,
        subject_role: CHECKED_PERSON.role,
        resource_type: "document",
        resource_id: null,
        action: "view",
        deny_reason: null,
        reason_chain: [],
        trace: [],
        remediation: [],
        troubleshooting_links: [],
        effective_permissions: [],
        request_id: "req-e2e-1",
        ...answer,
      });
      return;
    }
    await fulfillJson(route, { items: [CHECKED_PERSON], total: 1 });
  });

  await page.addInitScript(injectSession(adminSession));
  await page.goto("/admin/people/access");
  await page.getByRole("combobox", { name: /^Person/ }).fill("dana");
  await page.getByRole("option", { name: /Dana Weber/ }).click();
  await expect(page.getByLabel("Item", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Action", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Check access" }).click();
  return asked;
}

test("access checker says that a person has access", async ({ page }) => {
  const asked = await checkAccess(page, {
    decision: "allow",
    extended_status: "allowed",
    matched_rule: "owner_admin_override",
    trace: [{ rule: "owner_admin_override", outcome: "allow", detail: null }],
  });

  await expect(page.getByRole("heading", { name: "Has access" })).toBeVisible();
  expect(asked).toHaveLength(1);
  expect(asked[0]).toMatchObject({ subject_user_id: "e2e-user-99" });
});

test("access checker says why access is missing and what helps", async ({
  page,
}) => {
  await checkAccess(page, {
    decision: "deny",
    extended_status: "denied",
    matched_rule: "role_permission",
    deny_reason: "insufficient_role",
    trace: [
      {
        rule: "role_permission",
        outcome: "deny",
        detail: "insufficient_role",
      },
    ],
    remediation: ["Upgrade the user's role to admin or owner."],
  });

  await expect(page.getByRole("heading", { name: "No access" })).toBeVisible();
  await expect(page.getByText(/upgrade the user/i)).toBeVisible();
});

// ── Conflicts tab: scan button triggers POST /conflicts/scan ──────────────────

test("Conflicts tab scan button calls scan API and shows result", async ({
  page,
}) => {
  await installBaseApiMocks(page);

  await page.route("**/api/v1/auth/effective-permissions", async (route) => {
    await fulfillJson(route, { permissions: adminPermissions });
  });

  let scanCalled = false;

  await page.route("**/api/v1/admin/permissions/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (
      url.pathname.includes("conflicts/scan") &&
      request.method() === "POST"
    ) {
      scanCalled = true;
      await fulfillJson(route, {
        conflicts_detected: 2,
        conflicts_created: 1,
        scan_duration_ms: 120,
        scanned_grants: 10,
        scanned_denies: 5,
        scanned_acl_mappings: 3,
      });
      return;
    }
    if (url.pathname.includes("conflicts")) {
      await fulfillJson(route, { items: [], total: 0, page: 1, page_size: 50 });
      return;
    }
    await fulfillJson(route, {
      items: [],
      roles: [],
      total: 0,
      page: 1,
      page_size: 50,
    });
  });

  await page.addInitScript(injectSession(adminSession));
  await page.goto("/admin/people/roles?tab=access");

  const conflictsTab = page.getByRole("tab", { name: /conflicts/i });
  await conflictsTab.click();

  const scanBtn = page.getByRole("button", { name: /scan/i }).first();
  await scanBtn.click();

  // Wait for the result banner to appear
  await expect(
    page
      .getByText(/2 conflict|detected/i)
      .or(page.getByText(/scan complete/i))
      .first(),
  ).toBeVisible({ timeout: 8000 });

  expect(scanCalled).toBe(true);
});

// ── Viewer cannot access admin pages ─────────────────────────────────────────

test("viewer is redirected away from admin pages", async ({ page }) => {
  await installBaseApiMocks(page);

  await page.route("**/api/v1/auth/effective-permissions", async (route) => {
    await fulfillJson(route, { permissions: viewerPermissions });
  });

  await page.route("**/api/v1/admin/**", async (route) => {
    await fulfillJson(route, { detail: "Forbidden" }, 403);
  });

  await page.addInitScript(injectSession(viewerSession));
  await page.goto("/admin/people/roles?tab=access");

  // The admin route allows owner/admin only; the route guard sends other
  // roles to the (locale-prefixed) forbidden page.
  await expect(page).toHaveURL(/\/forbidden$/, { timeout: 10_000 });
});

// ── Security: no provider secrets in API response ─────────────────────────────

test("access checker does not show unknown fields of the answer", async ({
  page,
}) => {
  await checkAccess(page, {
    decision: "allow",
    extended_status: "allowed",
    matched_rule: "owner_admin_override",
    // An extra field with a secret: the page must not show it.
    _internal_token: "sk-SHOULD_NOT_APPEAR_IN_PAGE",
  });
  await expect(page.getByRole("heading", { name: "Has access" })).toBeVisible();

  const content = await page.content();
  expect(content).not.toContain("SHOULD_NOT_APPEAR_IN_PAGE");
});

// ── Auth redirect: unauthenticated user cannot access any protected page ──────

test("unauthenticated user is redirected to login", async ({ page }) => {
  await installBaseApiMocks(page);

  await page.route("**/api/v1/auth/effective-permissions", async (route) => {
    await fulfillJson(route, { detail: "Unauthorized" }, 401);
  });

  // Do NOT inject session → unauthenticated
  await page.goto("/admin/people/roles?tab=access");

  // Should land on login page or auth redirect
  await expect(
    page
      .getByRole("button", { name: /sign in|log in|login/i })
      .or(page.locator("form[action*='login'], input[type='email']"))
      .first(),
  ).toBeVisible({ timeout: 8000 });
});
