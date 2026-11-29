import { describe, expect, it } from "vitest";

import ar from "@/i18n/messages/ar.json";
import de from "@/i18n/messages/de.json";
import en from "@/i18n/messages/en.json";
import es from "@/i18n/messages/es.json";
import fa from "@/i18n/messages/fa.json";
import fr from "@/i18n/messages/fr.json";
import { REPORT_OVERVIEW_SOURCES } from "@/lib/reports-overview";

const LOCALES = { ar, de, en, es, fa, fr };

describe("reports overview data source labels", () => {
  // A failed source is named in the partial-data warning; a missing label shows the raw
  // key and logs MISSING_MESSAGE.
  it.each(Object.entries(LOCALES))("%s labels every source", (_, messages) => {
    const labels = messages.reports.overview.dataSources as Record<
      string,
      string
    >;
    for (const source of REPORT_OVERVIEW_SOURCES) {
      expect(labels[source], source).toEqual(expect.any(String));
      expect(labels[source].trim(), source).not.toBe("");
    }
  });
});
