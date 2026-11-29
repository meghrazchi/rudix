import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import ar from "@/i18n/messages/ar.json";
import de from "@/i18n/messages/de.json";
import en from "@/i18n/messages/en.json";
import es from "@/i18n/messages/es.json";
import fa from "@/i18n/messages/fa.json";
import fr from "@/i18n/messages/fr.json";

const LOCALES = { ar, de, en, es, fa, fr };

// Read only with t.raw(), so never parsed (code samples with literal braces).
const RAW_KEYS = new Set(["public.hr.security.codeSample"]);

function leafKeys(value: unknown, prefix = ""): string[] {
  if (typeof value === "string") return [prefix];
  if (value === null || typeof value !== "object") return [];
  return Object.entries(value).flatMap(([key, child]) =>
    leafKeys(child, prefix ? `${prefix}.${key}` : key),
  );
}

describe("message syntax", () => {
  // A message the ICU parser rejects (for example "<site-id>", read as an unclosed tag)
  // renders as an error on the page. Missing arguments are a formatting concern of the
  // call site and are not reported here.
  it.each(Object.entries(LOCALES))(
    "%s messages all parse",
    (locale, messages) => {
      const invalid: string[] = [];
      const t = createTranslator({
        locale,
        messages,
        onError: (error) => {
          if (error.code === "INVALID_MESSAGE") invalid.push(error.message);
        },
      });
      for (const key of leafKeys(messages).filter((k) => !RAW_KEYS.has(k))) {
        (t as unknown as (k: string) => string)(key);
      }
      expect(invalid).toEqual([]);
    },
  );
});
