import { getLocaleDirection } from "@/i18n/direction";
import { LOCALE_COOKIE_NAME, type SupportedLocale } from "@/i18n/routing";
import { getHtmlLang } from "@/lib/i18n-format";

export function getInitials(name: string): string {
  const parts = name
    .split(/[\s._@-]+/)
    .filter(Boolean)
    .slice(0, 2);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
}

/** "sam.lee@example.com" becomes "Sam Lee". */
export function deriveDisplayName(email: string): string {
  return email
    .split("@")[0]
    .split(/[._-]/)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export function applyDisplayLanguage(locale: SupportedLocale): void {
  document.cookie = `${LOCALE_COOKIE_NAME}=${locale}; path=/; samesite=lax; max-age=${60 * 60 * 24 * 365}`;
  document.documentElement.lang = getHtmlLang(locale);
  document.documentElement.dir = getLocaleDirection(locale);
}

/** "America/New_York" becomes "New York (GMT-5)", with the offset of today. */
export function timeZoneLabel(timeZone: string): string {
  const city = timeZone.slice(timeZone.lastIndexOf("/") + 1).replace("_", " ");
  const offset = new Intl.DateTimeFormat("en", {
    timeZone,
    timeZoneName: "shortOffset",
  })
    .formatToParts(new Date())
    .filter((part) => part.type === "timeZoneName")
    .map((part) => part.value)
    .join("");
  return `${city} (${offset})`;
}
