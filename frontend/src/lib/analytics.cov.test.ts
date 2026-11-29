import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
const readSession = vi.fn();
const hasConsent = vi.fn();
const readConsent = vi.fn();
const runtimeConfig = vi.fn();

vi.mock("@/lib/api/request", () => ({
  apiRequest: (...a: unknown[]) => apiRequest(...a),
}));
vi.mock("@/lib/auth-session", () => ({
  readSessionFromStorage: () => readSession(),
}));
vi.mock("@/lib/consent", () => ({
  hasCurrentConsent: () => hasConsent(),
  readConsentRecord: () => readConsent(),
}));
vi.mock("@/lib/runtime-config", () => ({
  getFrontendRuntimeConfig: () => runtimeConfig(),
}));

import {
  hasAnalyticsConsent,
  readAnalyticsConsentDecisions,
  trackActivationEvent,
  trackAnalyticsEvent,
  trackFeatureEvent,
  trackOnboardingEvent,
  trackPageView,
} from "@/lib/analytics";

function cfg(enabled: boolean, matomo = true) {
  return {
    features: { analyticsEnabled: enabled },
    analytics: {
      matomoUrl: matomo ? "https://m.test" : null,
      matomoSiteId: matomo ? "1" : null,
    },
  };
}

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({});
  readSession.mockReset();
  readSession.mockReturnValue({ organizationId: "org-1" });
  hasConsent.mockReset();
  hasConsent.mockReturnValue(true);
  readConsent.mockReset();
  runtimeConfig.mockReset();
  runtimeConfig.mockReturnValue(cfg(true));
  window.localStorage.clear();
  delete window._paq;
});

describe("analytics", () => {
  it("does nothing without consent or when disabled", async () => {
    hasConsent.mockReturnValue(false);
    await trackAnalyticsEvent("feature.chat.viewed", { surface: "app" });
    expect(apiRequest).not.toHaveBeenCalled();
    expect(hasAnalyticsConsent()).toBe(false);

    hasConsent.mockReturnValue(true);
    runtimeConfig.mockReturnValue(cfg(false));
    await trackAnalyticsEvent("feature.chat.viewed", { surface: "app" });
    expect(apiRequest).not.toHaveBeenCalled();
    expect(window._paq).toBeUndefined();
  });

  it("sends a sanitized payload to the backend and Matomo", async () => {
    await trackAnalyticsEvent("feature.chat.question_submitted", {
      surface: "app",
      route: "chat",
      pageKey: "  chat-page ",
      entityId: " ",
      count: 2,
    });
    expect(apiRequest).toHaveBeenCalledWith("/analytics/events", {
      method: "POST",
      retry: false,
      json: expect.objectContaining({
        event_name: "feature.chat.question_submitted",
        schema_version: 1,
        surface: "app",
        route: "/chat",
        page_key: "chat-page",
        entity_id: null,
        count: 2,
        has_citations: null,
      }),
    });
    expect(window._paq).toEqual([
      ["trackEvent", "feature", "chat.question_submitted", "chat-page"],
    ]);
  });

  it("skips Matomo when it is not configured", async () => {
    runtimeConfig.mockReturnValue(cfg(true, false));
    await trackAnalyticsEvent("feature.chat.viewed", { surface: "app" });
    expect(window._paq).toBeUndefined();
    expect(apiRequest).toHaveBeenCalledTimes(1);
  });

  it("does not call the backend without an organization session", async () => {
    readSession.mockReturnValue(null);
    await trackAnalyticsEvent("feature.chat.viewed", { surface: "app" });
    expect(apiRequest).not.toHaveBeenCalled();
  });

  it("swallows backend errors", async () => {
    apiRequest.mockRejectedValue(new Error("boom"));
    await expect(
      trackAnalyticsEvent("feature.chat.viewed", { surface: "app" }),
    ).resolves.toBeUndefined();
  });

  it("respects sendToBackend=false", async () => {
    await trackAnalyticsEvent(
      "feature.chat.viewed",
      { surface: "app", featureArea: "chat" },
      { sendToBackend: false },
    );
    expect(apiRequest).not.toHaveBeenCalled();
    expect(window._paq?.[0]).toEqual([
      "trackEvent",
      "feature",
      "chat.viewed",
      "chat",
    ]);
  });

  it("dedupes with dedupeOnce and persists keys", async () => {
    const payload = { surface: "app" as const, route: "/x", entityId: "e1" };
    await trackAnalyticsEvent("feature.chat.viewed", payload, {
      dedupeOnce: true,
    });
    await trackAnalyticsEvent("feature.chat.viewed", payload, {
      dedupeOnce: true,
    });
    expect(apiRequest).toHaveBeenCalledTimes(1);
    const stored = JSON.parse(
      window.localStorage.getItem("rudix.analytics.v1") ?? "[]",
    );
    expect(stored).toHaveLength(1);
    expect(stored[0].key).toBe("feature.chat.viewed|app|/x||e1|");
    await trackAnalyticsEvent("feature.chat.viewed", {
      surface: "app",
      dedupeKey: "k",
    });
    await trackAnalyticsEvent("feature.chat.viewed", {
      surface: "app",
      dedupeKey: "k",
    });
    expect(apiRequest).toHaveBeenCalledTimes(2);
  });

  it("ignores corrupted storage and caps stored keys at 200", async () => {
    window.localStorage.setItem("rudix.analytics.v1", "{not json");
    await trackAnalyticsEvent("feature.chat.viewed", {
      surface: "app",
      dedupeKey: "a",
    });
    expect(apiRequest).toHaveBeenCalledTimes(1);
    window.localStorage.setItem("rudix.analytics.v1", '{"a":1}');
    await trackAnalyticsEvent("feature.chat.viewed", {
      surface: "app",
      dedupeKey: "b",
    });
    const many = Array.from({ length: 205 }, (_, i) => ({
      key: `k${i}`,
      recordedAt: i,
    }));
    window.localStorage.setItem(
      "rudix.analytics.v1",
      JSON.stringify([...many, { key: "" }, null, { key: "z" }]),
    );
    await trackAnalyticsEvent("feature.chat.viewed", {
      surface: "app",
      dedupeKey: "fresh",
    });
    const stored = JSON.parse(
      window.localStorage.getItem("rudix.analytics.v1") ?? "[]",
    );
    expect(stored).toHaveLength(200);
    expect(stored.at(-1).key).toBe("fresh");
  });

  it("trackPageView picks the event by surface and area", async () => {
    await trackPageView({
      pageKey: "home",
      route: "/",
      surface: "public",
      featureArea: "public",
      locale: "en",
    });
    expect(apiRequest).not.toHaveBeenCalled();
    expect(window._paq?.[0][2]).toBe("public_page.viewed");

    const cases: Array<
      [Parameters<typeof trackPageView>[0]["featureArea"], string]
    > = [
      ["documents", "documents.viewed"],
      ["dashboard", "dashboard.viewed"],
      ["chat", "chat.viewed"],
      ["evaluations", "evaluations.viewed"],
      ["settings", "settings.viewed"],
      ["connectors", "connectors.viewed"],
    ];
    for (const [area, action] of cases) {
      window._paq = [];
      await trackPageView({
        pageKey: `p-${area}`,
        route: "/r",
        surface: "app",
        featureArea: area,
      });
      expect(window._paq[0][2]).toBe(action);
    }
    expect(apiRequest).toHaveBeenCalledTimes(cases.length);

    window._paq = [];
    await trackPageView({
      pageKey: "adm",
      route: "/admin",
      surface: "admin",
      featureArea: "admin",
    });
    expect(window._paq[0][2]).toBe("settings.viewed");
    window._paq = [];
    await trackPageView({
      pageKey: "oth",
      route: "/o",
      surface: "app",
      featureArea: "admin",
    });
    expect(window._paq[0][2]).toBe("public_page.viewed");
  });

  it("activation events are deduped, feature events are not", async () => {
    await trackActivationEvent("activation.first_upload", { surface: "app" });
    await trackActivationEvent("activation.first_upload", { surface: "app" });
    expect(apiRequest).toHaveBeenCalledTimes(1);
    await trackFeatureEvent("feature.chat.viewed", { surface: "app" });
    await trackFeatureEvent("feature.chat.viewed", { surface: "app" });
    expect(apiRequest).toHaveBeenCalledTimes(3);
  });

  it("onboarding events map to settings views with the source tag", async () => {
    for (const name of [
      "onboarding_sample_docs_loaded",
      "onboarding_tour_completed",
      "onboarding_step_complete",
    ] as const) {
      apiRequest.mockClear();
      await trackOnboardingEvent(name, { step: 1 });
      const body = apiRequest.mock.calls[0][1].json;
      expect(body.event_name).toBe("feature.settings.viewed");
      expect(body.source).toBe(name);
      expect(body.route).toBe("/organization-onboarding");
    }
    hasConsent.mockReturnValue(false);
    apiRequest.mockClear();
    await trackOnboardingEvent("onboarding_dismissed");
    expect(apiRequest).not.toHaveBeenCalled();
  });

  it("exposes consent decisions", () => {
    readConsent.mockReturnValue({ decisions: { analytics: true } });
    expect(readAnalyticsConsentDecisions()).toEqual({ analytics: true });
    readConsent.mockReturnValue(null);
    expect(readAnalyticsConsentDecisions()).toBeNull();
    expect(hasAnalyticsConsent()).toBe(true);
  });
});
