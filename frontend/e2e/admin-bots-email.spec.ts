import { expect, test, type Page, type Route } from "@playwright/test";

import { ADMIN_PERMISSIONS } from "./support/permissions";

import { mockCorsHeaders } from "./support/mock-cors";

// R09-04, R09-05, R09-06 (v090-C1): bots and email administration entirely through the UI,
// against a mocked API. The Slack redirect is intercepted; nothing leaves the browser.

const SESSION_STORAGE_KEY = "rudix.session.v1";
const ORG_ID = "c8ae2f17-c58e-499e-88bf-e6b0a8648c21";
const RUDIX_USER = "5b0f8a52-3f3a-4a8f-9a0a-2b7e1d9c4e11";
const SLACK_AUTHORIZE = "https://slack.com/oauth/v2/authorize?state=e2e";

function session(role: "admin" | "member") {
  return {
    userId: "e2e-admin",
    email: "admin@example.com",
    role,
    organizationId: ORG_ID,
    organizationName: "Rudix E2E Org",
    accessToken: "e2e-access-token",
    refreshToken: "e2e-refresh-token",
  };
}

async function seedSession(page: Page, role: "admin" | "member") {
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

type MockState = {
  installations: Array<Record<string, unknown>>;
  config: Record<string, unknown>;
  mappings: Array<Record<string, unknown>>;
  requests: Array<{ method: string; path: string; body: unknown }>;
};

function slackInstallation(status = "enabled", configured = true) {
  return {
    id: "inst-slack",
    organization_id: ORG_ID,
    provider: "slack",
    external_workspace_id: "T-E2E",
    external_tenant_id: null,
    external_team_id: null,
    display_name: "E2E Slack",
    status,
    default_source_scope: null,
    config: {},
    credential: {
      configured,
      fingerprint: configured ? "fp" : null,
      encryption_key_id: null,
      encryption_algorithm: null,
      scopes: [],
      expires_at: null,
    },
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
  };
}

async function installMocks(page: Page, state: MockState) {
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const method = request.method();
    const path = new URL(request.url()).pathname.replace(/^\/api\/v1/, "");
    if (method === "OPTIONS") {
      await route.fulfill({ status: 200, headers: mockCorsHeaders(request) });
      return;
    }
    const body = request.postData() ? JSON.parse(request.postData()!) : null;
    state.requests.push({ method, path, body });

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
      return json(route, { permissions: ADMIN_PERMISSIONS });
    }
    if (path === "/admin/bots/installations" && method === "GET") {
      return json(route, {
        items: state.installations,
        total: state.installations.length,
      });
    }
    if (path === "/admin/bots/slack/oauth/start") {
      return json(route, {
        authorization_url: SLACK_AUTHORIZE,
        state: "e2e",
        redirect_uri: "http://127.0.0.1/api/v1/bots/slack/oauth/callback",
        scopes: ["commands"],
        expires_in_seconds: 600,
      });
    }
    if (path.endsWith("/channel-scopes")) {
      if (method === "PUT") state.config = body;
      return json(route, {
        installation_id: "inst-slack",
        config: state.config,
      });
    }
    if (path.endsWith("/mappings")) {
      if (method === "PUT") {
        state.mappings = [
          {
            id: "map-1",
            installation_id: "inst-slack",
            organization_id: ORG_ID,
            rudix_user_id: body.rudix_user_id,
            external_user_id: body.external_user_id,
            external_email: body.external_email,
            status: body.status,
            created_at: "2026-11-01T00:00:00Z",
            updated_at: "2026-11-01T00:00:00Z",
          },
        ];
        return json(route, state.mappings[0]);
      }
      return json(route, {
        items: state.mappings,
        total: state.mappings.length,
      });
    }
    if (path.endsWith("/usage")) {
      return json(route, {
        installation_id: "inst-slack",
        days: 30,
        since: "2026-10-29T00:00:00Z",
        totals: { requested: 5, completed: 4, rejected_scope: 1 },
        total_requests: 5,
        distinct_users: 3,
        last_activity_at: "2026-11-27T10:00:00Z",
        daily: [],
      });
    }
    if (path.endsWith("/disconnect")) {
      state.installations = [slackInstallation("disabled", false)];
      return json(route, state.installations[0]);
    }
    if (path.startsWith("/admin/access-debugger/users")) {
      return json(route, {
        items: [
          {
            user_id: RUDIX_USER,
            display_name: "Dana Weber",
            email: "dana@rudix.test",
            role: "member",
          },
        ],
        total: 1,
      });
    }
    if (path === "/collections") {
      return json(route, {
        items: [{ collection_id: "col-hr", name: "HR handbook" }],
        total: 1,
        limit: 20,
        offset: 0,
      });
    }
    if (path === "/admin/email/status") {
      return json(route, {
        enabled: true,
        provider: "smtp",
        from_address: "noreply@rudix.test",
        from_name: "Rudix",
        reply_to_set: false,
        provider_configured: true,
        test_send_restricted_to_self: false,
        deliveries_24h: { sent: 12, failed: 1, queued: 0 },
      });
    }
    if (path === "/admin/email/templates") {
      return json(route, {
        items: [{ name: "invite.html" }, { name: "security_alert.html" }],
      });
    }
    if (path === "/admin/email/preview") {
      return json(route, {
        template_name: body.template_name,
        html: `<html><body><h1>Preview ${body.template_name}</h1></body></html>`,
      });
    }
    if (path === "/admin/email/test-send") {
      return json(route, { sent: true, provider: "smtp", detail: null });
    }
    if (path === "/admin/email/delivery-logs") {
      const status = new URL(request.url()).searchParams.get("status");
      const items = [
        { id: "l1", status: "sent", recipient_email: "a@rudix.test" },
        { id: "l2", status: "failed", recipient_email: "b@rudix.test" },
      ]
        .filter((item) => !status || item.status === status)
        .map((item) => ({
          ...item,
          event_type: "invite_received",
          subject: `Subject ${item.id}`,
          provider: "smtp",
          attempt_count: 1,
          provider_message_id: null,
          created_at: "2026-11-27T10:00:00Z",
        }));
      return json(route, { items, total: items.length, limit: 25, offset: 0 });
    }
    if (path === "/connectors/providers") {
      return json(route, {
        items: ["confluence", "google_drive", "notion"].map((key) => ({
          key,
          display_name:
            key === "google_drive"
              ? "Google Drive"
              : key[0].toUpperCase() + key.slice(1),
          enabled_by_default: true,
          has_oauth: true,
          capabilities: {
            auth_type: "oauth2",
            capabilities: [],
            rate_limits: [],
            export_formats: [],
            max_page_size: 100,
            notes: null,
          },
          config_schema: {},
        })),
        total: 3,
      });
    }
    if (path === "/connectors/connections") {
      return json(route, { items: [], total: 0 });
    }
    return json(route, { detail: `No e2e mock for ${method} ${path}` }, 404);
  });
}

async function waitForApp(page: Page) {
  const loading = page.getByRole("heading", { name: "Loading session" });
  if (await loading.isVisible().catch(() => false)) {
    await expect(loading).toBeHidden({ timeout: 30_000 });
  }
}

function newState(): MockState {
  return {
    installations: [],
    config: {
      channel_scopes: [],
      allowed_scope_modes: ["all", "collection", "documents", "none"],
      require_channel_mapping: false,
    },
    mappings: [],
    requests: [],
  };
}

test.describe("Admin bots and email (R09-04, R09-05, R09-06)", () => {
  test("configures a Slack bot entirely through the UI", async ({ page }) => {
    const state = newState();
    await installMocks(page, state);
    await seedSession(page, "admin");
    await page.route("https://slack.com/**", (route) =>
      route.fulfill({
        status: 200,
        contentType: "text/html",
        body: "<html><body><h1>Slack consent</h1></body></html>",
      }),
    );

    await page.goto("/admin/ai/bots");
    await waitForApp(page);
    await expect(page.getByText("No bots connected yet")).toBeVisible({
      timeout: 15_000,
    });

    await page.getByRole("button", { name: "Connect Slack" }).click();
    await page.waitForURL(/^https:\/\/slack\.com\/oauth\/v2\/authorize/);
    await expect(
      page.getByRole("heading", { name: "Slack consent" }),
    ).toBeVisible();

    // Slack sends the admin back after the callback created the installation.
    state.installations = [slackInstallation()];
    await page.goto("/admin/ai/bots");
    await waitForApp(page);
    await page.getByRole("button", { name: "E2E Slack", exact: true }).click();
    await page.getByRole("button", { name: "Add channel" }).click();
    const channel = page.getByRole("dialog");
    await channel.getByLabel(/^Channel ID/).fill("C-HR");
    await channel.getByLabel(/^Name/).fill("HR channel");
    await channel.getByRole("checkbox", { name: "HR handbook" }).check();
    await channel.getByRole("button", { name: "Add channel" }).click();
    await expect(page.getByText("HR channel")).toBeVisible();
    await page
      .getByRole("checkbox", { name: "General questions without documents" })
      .uncheck();
    await page
      .getByRole("checkbox", { name: "Answer only in the channels above" })
      .check();
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect.poll(() => state.config.require_channel_mapping).toBe(true);
    expect(state.config).toEqual({
      channel_scopes: [
        {
          channel_id: "C-HR",
          label: "HR channel",
          collection_ids: ["col-hr"],
          document_ids: [],
          scope_label_id: null,
        },
      ],
      allowed_scope_modes: ["all", "collection", "documents"],
      require_channel_mapping: true,
    });

    await page.getByRole("button", { name: "Add person" }).click();
    const person = page.getByRole("dialog");
    await person.getByLabel(/^Slack or Teams ID/).fill("U-E2E");
    await person.getByRole("combobox", { name: /^Person/ }).fill("dana");
    await page.getByRole("option", { name: /Dana Weber/ }).click();
    await person.getByRole("button", { name: "Add person" }).click();
    await expect(page.getByRole("cell", { name: "U-E2E" })).toBeVisible();

    const usage = page.getByRole("region", { name: "Usage" });
    await expect(usage.getByText("Questions")).toBeVisible();
    await expect(usage.getByText("5", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: "Disconnect" }).first().click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("button", { name: "Disconnect" }).click();
    await expect(page.getByText("Disconnected", { exact: true })).toBeVisible();

    expect(
      state.requests.some(
        (r) => r.method === "POST" && r.path.endsWith("/disconnect"),
      ),
    ).toBe(true);
  });

  test("email page: status, test send, filtered log, preview", async ({
    page,
  }) => {
    const state = newState();
    await installMocks(page, state);
    await seedSession(page, "admin");

    await page.goto("/admin/organization/email");
    await waitForApp(page);
    await expect(
      page.getByText("Last 24 hours: 12 sent, 1 failed, 0 waiting."),
    ).toBeVisible({ timeout: 15_000 });

    await page.getByRole("button", { name: "Send a test email" }).click();
    const send = page.getByRole("dialog", { name: "Send a test email" });
    await send.getByLabel("Recipient").fill("ops@rudix.test");
    await send.getByRole("button", { name: "Send", exact: true }).click();
    await expect(page.getByText("Test email sent through smtp.")).toBeVisible();
    const sent = state.requests.find(
      (r) => r.path === "/admin/email/test-send",
    );
    expect(sent?.body).toMatchObject({ recipient_email: "ops@rudix.test" });
    await page.keyboard.press("Escape");

    await expect(page.getByText("b@rudix.test")).toBeVisible();
    await page.getByRole("combobox", { name: "Status" }).selectOption("sent");
    await expect(page.getByText("b@rudix.test")).toHaveCount(0);
    await expect(page.getByText("a@rudix.test")).toBeVisible();

    await page.getByRole("tab", { name: "Sender" }).click();
    await expect(page.getByText("smtp", { exact: true })).toBeVisible();

    await page.getByRole("tab", { name: "Templates" }).click();
    const frame = page.frameLocator('iframe[title="Preview of Invitations"]');
    await expect(
      frame.getByRole("heading", { name: "Preview invite.html" }),
    ).toBeVisible();
    await expect(
      page.locator('iframe[title="Preview of Invitations"]'),
    ).toHaveAttribute("sandbox", "");
  });

  test("a member sees the forbidden state on both pages", async ({ page }) => {
    const state = newState();
    await installMocks(page, state);
    await seedSession(page, "member");

    // The admin route gate answers before the page; either way no admin data loads.
    for (const path of ["/admin/ai/bots", "/admin/organization/email"]) {
      await page.goto(path);
      await waitForApp(page);
      await expect(
        page.getByRole("region", { name: "Forbidden state" }),
      ).toBeVisible({ timeout: 15_000 });
    }
    expect(state.requests.some((r) => r.path.startsWith("/admin/"))).toBe(
      false,
    );
  });

  test("the connectors page shows no 'Soon' or 'Notify me'", async ({
    page,
  }) => {
    const state = newState();
    await installMocks(page, state);
    await seedSession(page, "admin");

    await page.goto("/admin/sources/connectors");
    await waitForApp(page);
    await expect(
      page.getByRole("heading", { name: "Google Drive" }),
    ).toBeVisible({
      timeout: 15_000,
    });
    await expect(page.getByText(/^Soon$/)).toHaveCount(0);
    await expect(page.getByText(/notify me/i)).toHaveCount(0);
    await expect(page.getByText(/coming soon/i)).toHaveCount(0);
    await expect(page.getByText(/jira/i)).toHaveCount(0);
  });
});
