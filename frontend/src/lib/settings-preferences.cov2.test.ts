import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const request = vi.hoisted(() => ({ apiRequest: vi.fn() }));
vi.mock("@/lib/api/request", () => request);

type Prefs = typeof import("@/lib/settings-preferences");

const STORAGE_KEY = "rudix.settings.preferences.v1";
const LOAD = "NEXT_PUBLIC_SETTINGS_PREFERENCES_LOAD_URL";
const SAVE = "NEXT_PUBLIC_SETTINGS_PREFERENCES_SAVE_URL";
const FALLBACK = "NEXT_PUBLIC_SETTINGS_PREFERENCES_LOCAL_FALLBACK";

async function load(): Promise<Prefs> {
  vi.resetModules();
  return import("@/lib/settings-preferences");
}

beforeEach(() => {
  request.apiRequest.mockReset();
  window.localStorage.clear();
  for (const key of [
    LOAD,
    SAVE,
    FALLBACK,
    "NEXT_PUBLIC_CHAT_TOP_K_MIN",
    "NEXT_PUBLIC_CHAT_TOP_K_MAX",
    "NEXT_PUBLIC_CHAT_TOP_K_DEFAULT",
  ]) {
    vi.stubEnv(key, "");
    delete process.env[key];
  }
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("top-k bounds from the environment", () => {
  it("uses 1..20 with a default of 5 when nothing is set", async () => {
    const mod = await load();
    expect(mod.settingsTopKBounds).toEqual({
      min: 1,
      max: 20,
      defaultValue: 5,
    });
  });

  it("reads configured bounds and clamps the default into them", async () => {
    vi.stubEnv("NEXT_PUBLIC_CHAT_TOP_K_MIN", "3");
    vi.stubEnv("NEXT_PUBLIC_CHAT_TOP_K_MAX", "8");
    vi.stubEnv("NEXT_PUBLIC_CHAT_TOP_K_DEFAULT", "50");
    const mod = await load();
    expect(mod.settingsTopKBounds).toEqual({ min: 3, max: 8, defaultValue: 8 });
    expect(mod.createDefaultSettingsPreferences().defaultTopK).toBe(8);
  });

  it("ignores non-numeric values and keeps max at or above min", async () => {
    vi.stubEnv("NEXT_PUBLIC_CHAT_TOP_K_MIN", "0");
    vi.stubEnv("NEXT_PUBLIC_CHAT_TOP_K_MAX", "abc");
    vi.stubEnv("NEXT_PUBLIC_CHAT_TOP_K_DEFAULT", "-4");
    const mod = await load();
    expect(mod.settingsTopKBounds).toEqual({
      min: 1,
      max: 20,
      defaultValue: 1,
    });
    vi.stubEnv("NEXT_PUBLIC_CHAT_TOP_K_MIN", "30");
    vi.stubEnv("NEXT_PUBLIC_CHAT_TOP_K_MAX", "10");
    const inverted = await load();
    expect(inverted.settingsTopKBounds.max).toBe(30);
  });
});

describe("loadSettingsPreferences", () => {
  it("normalizes a remote snake_case payload and caches it locally", async () => {
    vi.stubEnv(LOAD, " /settings/preferences ");
    request.apiRequest.mockResolvedValue({
      default_top_k: 7.9,
      confidence_threshold: 55,
      rerank_enabled: false,
      developer_mode: true,
      answer_detail_level: "detailed",
      show_confidence_score: true,
      expand_citations: true,
      notifications: {
        product_updates: false,
        security_alerts: false,
        document_processing: false,
        failed_indexing: false,
        evaluation_completion: false,
        billing_warnings: false,
      },
    });
    const mod = await load();
    const prefs = await mod.loadSettingsPreferences();
    expect(request.apiRequest).toHaveBeenCalledWith("/settings/preferences", {
      method: "GET",
      retry: false,
    });
    expect(prefs).toMatchObject({
      defaultTopK: 7,
      confidenceThreshold: 55,
      rerankEnabled: false,
      developerMode: true,
      answerDetailLevel: "detailed",
      showConfidenceScore: true,
      expandCitations: true,
    });
    expect(Object.values(prefs.notifications).every((v) => v === false)).toBe(
      true,
    );
    expect(
      JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "{}"),
    ).toMatchObject({ default_top_k: 7 });
  });

  it("accepts camelCase and top_k aliases and falls back per field", async () => {
    vi.stubEnv(LOAD, "/p");
    request.apiRequest.mockResolvedValueOnce({
      top_k: 4,
      confidenceThreshold: 10,
      rerankEnabled: false,
      developerMode: true,
      answerDetailLevel: "brief",
      showConfidenceScore: true,
      expandCitations: true,
      notifications: {
        productUpdates: false,
        securityAlerts: false,
        documentProcessing: false,
        failedIndexing: false,
        evaluationCompletion: false,
        billingWarnings: false,
      },
    });
    const mod = await load();
    const camel = await mod.loadSettingsPreferences();
    expect(camel).toMatchObject({
      defaultTopK: 4,
      confidenceThreshold: 10,
      answerDetailLevel: "brief",
      rerankEnabled: false,
    });
    expect(camel.notifications.billingWarnings).toBe(false);

    const defaults = mod.createDefaultSettingsPreferences();
    request.apiRequest.mockResolvedValueOnce({
      defaultTopK: "many",
      confidence_threshold: Number.NaN,
      rerank_enabled: "yes",
      answer_detail_level: "enormous",
      notifications: null,
    });
    await expect(mod.loadSettingsPreferences()).resolves.toEqual(defaults);
  });

  it.each([["string"], [null], [[1, 2]], [42]])(
    "uses defaults for a non-object remote payload %j",
    async (payload) => {
      vi.stubEnv(LOAD, "/p");
      request.apiRequest.mockResolvedValue(payload);
      const mod = await load();
      await expect(mod.loadSettingsPreferences()).resolves.toEqual(
        mod.createDefaultSettingsPreferences(),
      );
    },
  );

  it("falls back to local storage when the remote load fails outside production", async () => {
    vi.stubEnv(LOAD, "/p");
    request.apiRequest.mockRejectedValue(new Error("down"));
    const mod = await load();
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ default_top_k: 9, answer_detail_level: "brief" }),
    );
    await expect(mod.loadSettingsPreferences()).resolves.toMatchObject({
      defaultTopK: 9,
      answerDetailLevel: "brief",
    });
  });

  it("rethrows the remote failure in production without the local fallback", async () => {
    vi.stubEnv(LOAD, "/p");
    vi.stubEnv("NODE_ENV", "production");
    request.apiRequest.mockRejectedValue(new Error("down"));
    const mod = await load();
    await expect(mod.loadSettingsPreferences()).rejects.toThrow("down");
  });

  it.each([["1"], ["TRUE"], [" yes "], ["on"]])(
    "keeps the local fallback in production when the flag is %s",
    async (flag) => {
      vi.stubEnv(LOAD, "/p");
      vi.stubEnv("NODE_ENV", "production");
      vi.stubEnv(FALLBACK, flag);
      request.apiRequest.mockRejectedValue(new Error("down"));
      const mod = await load();
      await expect(mod.loadSettingsPreferences()).resolves.toEqual(
        mod.createDefaultSettingsPreferences(),
      );
    },
  );

  it.each([["0"], ["false"], ["no"], ["off"], ["maybe"]])(
    "rethrows in production when the fallback flag is %s",
    async (flag) => {
      vi.stubEnv(LOAD, "/p");
      vi.stubEnv("NODE_ENV", "production");
      vi.stubEnv(FALLBACK, flag);
      request.apiRequest.mockRejectedValue(new Error("down"));
      const mod = await load();
      await expect(mod.loadSettingsPreferences()).rejects.toThrow("down");
    },
  );

  it("returns defaults when stored data is missing, malformed or invalid", async () => {
    const mod = await load();
    const defaults = mod.createDefaultSettingsPreferences();
    await expect(mod.loadSettingsPreferences()).resolves.toEqual(defaults);
    window.localStorage.setItem(STORAGE_KEY, "{bad");
    await expect(mod.loadSettingsPreferences()).resolves.toEqual(defaults);
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ default_top_k: 999 }),
    );
    await expect(mod.loadSettingsPreferences()).resolves.toEqual(defaults);
  });

  it("treats a whitespace-only load URL as unset", async () => {
    vi.stubEnv(LOAD, "   ");
    const mod = await load();
    await mod.loadSettingsPreferences();
    expect(request.apiRequest).not.toHaveBeenCalled();
  });

  it("does not touch storage without a window", async () => {
    const mod = await load();
    vi.stubGlobal("window", undefined);
    await expect(mod.loadSettingsPreferences()).resolves.toEqual(
      mod.createDefaultSettingsPreferences(),
    );
  });
});

describe("persistSettingsPreferences", () => {
  it("posts a snake_case payload and reports remote scope", async () => {
    vi.stubEnv(SAVE, "/settings/save");
    request.apiRequest.mockResolvedValue({});
    const mod = await load();
    const prefs = {
      ...mod.createDefaultSettingsPreferences(),
      defaultTopK: 6,
      developerMode: true,
    };
    const result = await mod.persistSettingsPreferences(prefs);
    expect(result).toEqual({ preferences: prefs, persistenceScope: "remote" });
    const [url, options] = request.apiRequest.mock.calls[0];
    expect(url).toBe("/settings/save");
    expect(options).toMatchObject({
      method: "POST",
      retry: false,
      json: {
        default_top_k: 6,
        developer_mode: true,
        answer_detail_level: "standard",
        notifications: { billing_warnings: true, product_updates: true },
      },
    });
  });

  it("reports local scope when the save fails but the fallback is allowed", async () => {
    vi.stubEnv(SAVE, "/settings/save");
    request.apiRequest.mockRejectedValue(new Error("down"));
    const mod = await load();
    const prefs = mod.createDefaultSettingsPreferences();
    await expect(mod.persistSettingsPreferences(prefs)).resolves.toEqual({
      preferences: prefs,
      persistenceScope: "local",
    });
  });

  it("rethrows a failed save in production without the fallback", async () => {
    vi.stubEnv(SAVE, "/settings/save");
    vi.stubEnv("NODE_ENV", "production");
    request.apiRequest.mockRejectedValue(new Error("nope"));
    const mod = await load();
    await expect(
      mod.persistSettingsPreferences(mod.createDefaultSettingsPreferences()),
    ).rejects.toThrow("nope");
  });

  it("validates before saving anything", async () => {
    const mod = await load();
    const bad = { ...mod.createDefaultSettingsPreferences(), defaultTopK: 99 };
    await expect(mod.persistSettingsPreferences(bad)).rejects.toThrow(
      /at most 20/,
    );
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
    const fractional = {
      ...mod.createDefaultSettingsPreferences(),
      confidenceThreshold: 50.5,
    };
    await expect(mod.persistSettingsPreferences(fractional)).rejects.toThrow(
      /whole number/,
    );
  });

  it("skips local storage during SSR", async () => {
    const mod = await load();
    vi.stubGlobal("window", undefined);
    await expect(
      mod.persistSettingsPreferences(mod.createDefaultSettingsPreferences()),
    ).resolves.toMatchObject({ persistenceScope: "local" });
  });
});

describe("toStoredSettingsPreferences", () => {
  it("coerces untrusted values to safe primitives", async () => {
    const mod = await load();
    const defaults = mod.createDefaultSettingsPreferences();
    const stored = mod.toStoredSettingsPreferences({
      ...defaults,
      defaultTopK: "9" as never,
      confidenceThreshold: Number.POSITIVE_INFINITY,
      rerankEnabled: "true" as never,
      answerDetailLevel: "weird" as never,
      notifications: {
        ...defaults.notifications,
        productUpdates: 1 as never,
      },
    });
    expect(stored).toMatchObject({
      default_top_k: defaults.defaultTopK,
      confidence_threshold: defaults.confidenceThreshold,
      rerank_enabled: false,
      answer_detail_level: "standard",
    });
    expect(stored.notifications.product_updates).toBe(false);
    expect(stored.notifications.security_alerts).toBe(true);
    expect(
      mod.toStoredSettingsPreferences({ ...defaults, defaultTopK: 3.9 })
        .default_top_k,
    ).toBe(3);
  });
});
