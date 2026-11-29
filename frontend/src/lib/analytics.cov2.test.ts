import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
const readSession = vi.fn();
const runtimeConfig = vi.fn();

vi.mock("@/lib/api/request", () => ({
  apiRequest: (...a: unknown[]) => apiRequest(...a),
}));
vi.mock("@/lib/auth-session", () => ({
  readSessionFromStorage: () => readSession(),
}));
vi.mock("@/lib/consent", () => ({
  hasCurrentConsent: () => true,
  readConsentRecord: () => null,
}));
vi.mock("@/lib/runtime-config", () => ({
  getFrontendRuntimeConfig: () => runtimeConfig(),
}));

import { trackAnalyticsEvent } from "@/lib/analytics";

function cfg(enabled: boolean) {
  return {
    features: { analyticsEnabled: enabled },
    analytics: { matomoUrl: "https://m.test", matomoSiteId: "1" },
  };
}

describe("analytics without a window or with drifting config", () => {
  beforeEach(() => {
    apiRequest.mockReset();
    readSession.mockReset();
    readSession.mockReturnValue({ organizationId: "org-1" });
    runtimeConfig.mockReset();
    runtimeConfig.mockReturnValue(cfg(true));
    window.localStorage.clear();
    delete window._paq;
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("is a no-op for storage, Matomo and backend during SSR", async () => {
    vi.stubGlobal("window", undefined);
    await trackAnalyticsEvent(
      "feature.chat.viewed",
      { surface: "app", route: "/chat" },
      { dedupeOnce: true },
    );
    expect(apiRequest).not.toHaveBeenCalled();
    expect(readSession).not.toHaveBeenCalled();
  });

  it("skips Matomo when config is disabled by the time it is read", async () => {
    runtimeConfig
      .mockReturnValueOnce(cfg(true))
      .mockReturnValueOnce(cfg(false));
    await trackAnalyticsEvent("feature.chat.viewed", { surface: "app" });
    expect(window._paq).toBeUndefined();
    expect(apiRequest).toHaveBeenCalledTimes(1);
  });

  it("ignores non-array stored dedupe data and malformed entries", async () => {
    window.localStorage.setItem("rudix.analytics.v1", "{}");
    const payload = { surface: "app" as const, route: "/a", entityId: "e" };
    await trackAnalyticsEvent("feature.chat.viewed", payload, {
      dedupeOnce: true,
    });
    expect(apiRequest).toHaveBeenCalledTimes(1);
  });

  it("tolerates localStorage write failures while deduping", async () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("quota");
    });
    await trackAnalyticsEvent(
      "feature.chat.viewed",
      { surface: "app", route: "/a" },
      { dedupeOnce: true },
    );
    expect(apiRequest).toHaveBeenCalledTimes(1);
  });
});
