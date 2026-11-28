import { afterEach, describe, expect, it } from "vitest";

import {
  createDefaultSettingsPreferences,
  loadSettingsPreferences,
  persistSettingsPreferences,
  type SettingsPreferences,
  toStoredSettingsPreferences,
} from "@/lib/settings-preferences";

const STORAGE_KEY = "rudix.settings.preferences.v1";

describe("settings preferences storage", () => {
  afterEach(() => {
    window.localStorage.clear();
  });

  it("stores the notification toggles as booleans", async () => {
    const defaults = createDefaultSettingsPreferences();
    const preferences: SettingsPreferences = {
      ...defaults,
      answerDetailLevel: "detailed",
      notifications: { ...defaults.notifications, billingWarnings: false },
    };

    const persisted = await persistSettingsPreferences(preferences);
    expect(persisted.persistenceScope).toBe("local");

    const stored = JSON.parse(
      window.localStorage.getItem(STORAGE_KEY) ?? "{}",
    ) as Record<string, unknown>;
    expect(stored.answer_detail_level).toBe("detailed");
    expect(stored.notifications).toEqual({
      product_updates: true,
      security_alerts: true,
      document_processing: true,
      failed_indexing: true,
      evaluation_completion: true,
      billing_warnings: false,
    });
    await expect(loadSettingsPreferences()).resolves.toEqual(preferences);
  });

  it("never lets free-form values reach the stored object", () => {
    const defaults = createDefaultSettingsPreferences();
    const tampered = {
      ...defaults,
      answerDetailLevel: "card 4111 1111 1111 1111",
      rerankEnabled: "yes",
      extra: "invoice-secret",
      notifications: {
        ...defaults.notifications,
        billingWarnings: "card 4111 1111 1111 1111",
        billingAddress: "1 Main St",
      },
    } as unknown as SettingsPreferences;

    const stored = toStoredSettingsPreferences(tampered);
    const serialized = JSON.stringify(stored);
    expect(serialized).not.toContain("4111");
    expect(serialized).not.toContain("invoice-secret");
    expect(serialized).not.toContain("Main St");
    expect(stored.answer_detail_level).toBe(defaults.answerDetailLevel);
    expect(stored.rerank_enabled).toBe(false);
    expect(stored.notifications.billing_warnings).toBe(false);
    expect(Object.keys(stored.notifications).sort()).toEqual([
      "billing_warnings",
      "document_processing",
      "evaluation_completion",
      "failed_indexing",
      "product_updates",
      "security_alerts",
    ]);
  });
});
