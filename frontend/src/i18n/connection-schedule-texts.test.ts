import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import en from "@/i18n/messages/en.json";
import ar from "@/i18n/messages/ar.json";
import de from "@/i18n/messages/de.json";
import es from "@/i18n/messages/es.json";
import fa from "@/i18n/messages/fa.json";
import fr from "@/i18n/messages/fr.json";

const LOCALES = { en, de, es, fr, fa, ar };

describe("texts of the sync schedules", () => {
  it.each(Object.entries(LOCALES))("format in %s", (locale, messages) => {
    const t = createTranslator({
      locale,
      messages: messages as typeof en,
      namespace: "connectors.detail.schedule",
      onError: (error) => {
        throw error;
      },
    });
    const texts = [1, 2, 6, 12].flatMap((count) => [
      t("everyHours", { count }),
      t("everyDays", { count }),
      t("everyMinutes", { count: count * 5 }),
      t("more", { count }),
    ]);
    expect(new Set(texts).size).toBe(texts.length);
    expect(texts.join(" ")).not.toMatch(/[{}#]/);
  });
});
