import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import { agentErrorText } from "@/components/chat/agent-error-text";
import ar from "@/i18n/messages/ar.json";
import de from "@/i18n/messages/de.json";
import en from "@/i18n/messages/en.json";
import es from "@/i18n/messages/es.json";
import fa from "@/i18n/messages/fa.json";
import fr from "@/i18n/messages/fr.json";

const CODES = Object.keys(en.chat.page.agentError);

describe("agentErrorText", () => {
  it.each(Object.entries({ en, de, es, fr, ar, fa }))(
    "says every known code in %s",
    (locale, messages) => {
      const t = createTranslator({
        locale,
        messages: messages as typeof en,
        namespace: "chat.page",
        onError: (error) => {
          throw error;
        },
      }) as unknown as (key: string) => string;
      const texts = CODES.map((code) =>
        agentErrorText({ code, message: "Server text." }, t),
      );
      expect(new Set(texts).size).toBe(CODES.length);
      expect(texts).not.toContain("Server text.");
    },
  );

  it("keeps the text of the server for an unknown or missing code", () => {
    const t = () => "translated";
    expect(agentErrorText({ code: "brand_new", message: "A." }, t)).toBe("A.");
    expect(agentErrorText({ message: "B." }, t)).toBe("B.");
  });
});
