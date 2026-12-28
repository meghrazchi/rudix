import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/request", () => ({ apiRequest }));

import * as email from "@/lib/api/admin-email";
import * as bots from "@/lib/api/bots";

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({});
});

describe("bots client (v090-C1)", () => {
  it("calls the admin bot routes", async () => {
    await bots.listBotInstallations();
    await bots.createBotInstallation({
      provider: "teams",
      external_workspace_id: "app",
      status: "enabled",
    });
    await bots.updateBotCredential("a/b", { bot_token: "t", scopes: [] });
    await bots.startSlackOAuth();
    await bots.getBotChannelScopes("i1");
    await bots.putBotChannelScopes("i1", {
      channel_scopes: [],
      allowed_scope_modes: ["all"],
      require_channel_mapping: false,
    });
    await bots.listBotUserMappings("i1");
    await bots.upsertBotUserMapping("i1", {
      external_user_id: "U",
      rudix_user_id: "u",
      status: "active",
    });
    await bots.getBotUsage("i1", 30);
    await bots.disconnectBotInstallation("i1");

    const calls = apiRequest.mock.calls.map(([path, init]) => [
      path,
      init?.method ?? "GET",
    ]);
    expect(calls).toEqual([
      ["/admin/bots/installations", "GET"],
      ["/admin/bots/installations", "POST"],
      ["/admin/bots/installations/a%2Fb/credential", "PUT"],
      ["/admin/bots/slack/oauth/start", "POST"],
      ["/admin/bots/installations/i1/channel-scopes", "GET"],
      ["/admin/bots/installations/i1/channel-scopes", "PUT"],
      ["/admin/bots/installations/i1/mappings", "GET"],
      ["/admin/bots/installations/i1/mappings", "PUT"],
      ["/admin/bots/installations/i1/usage", "GET"],
      ["/admin/bots/installations/i1/disconnect", "POST"],
    ]);
    expect(apiRequest.mock.calls[8][1]).toEqual({ query: { days: 30 } });
  });
});

describe("admin email client (v090-C1)", () => {
  it("calls the admin email routes with filters", async () => {
    await email.getEmailStatus();
    await email.listEmailTemplates();
    await email.previewEmailTemplate("invite.html", "de");
    await email.sendTestEmail({
      recipient_email: "a@b.co",
      event_type: "invite_received",
      template_name: "invite.html",
      subject: "Test",
      language: "en",
    });
    await email.listEmailDeliveryLogs({
      status: "failed",
      event_type: "",
      recipient: "  A@B.co ",
      from: "2026-11-01T10:00",
      to: "not-a-date",
      limit: 25,
      offset: 50,
    });
    await email.getMyNotificationPreferences();
    await email.updateMyNotificationPreference("upload_failed", false);

    const paths = apiRequest.mock.calls.map(([path]) => path);
    expect(paths).toEqual([
      "/admin/email/status",
      "/admin/email/templates",
      "/admin/email/preview",
      "/admin/email/test-send",
      "/admin/email/delivery-logs",
      "/admin/email/preferences/me",
      "/admin/email/preferences/me",
    ]);
    const query = apiRequest.mock.calls[4][1].query;
    expect(query.status).toBe("failed");
    expect(query.event_type).toBeUndefined();
    expect(query.recipient).toBe("A@B.co");
    expect(query.from).toBe(new Date("2026-11-01T10:00").toISOString());
    expect(query.to).toBeUndefined();
    expect(query.offset).toBe(50);
    expect(JSON.parse(apiRequest.mock.calls[6][1].body)).toEqual({
      event_type: "upload_failed",
      email_enabled: false,
    });
  });
});
