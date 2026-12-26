"use client";

import { useLocale, useTranslations } from "next-intl";
import { useTransition } from "react";

import { usePathname, useRouter } from "@/i18n/navigation";
import { SUPPORTED_LOCALES, type SupportedLocale } from "@/i18n/routing";

type LanguageSwitcherVariant = "select" | "buttons";

type LanguageSwitcherProps = {
  variant?: LanguageSwitcherVariant;
  className?: string;
  /** Replaces the default select styling (e.g. themed public surfaces). */
  selectClassName?: string;
  /** Unique id when more than one switcher renders on a page. */
  selectId?: string;
};

const LOCALE_FLAGS: Record<SupportedLocale, string> = {
  en: "🇬🇧",
  de: "🇩🇪",
  es: "🇪🇸",
  fr: "🇫🇷",
  ar: "🇸🇦",
  fa: "🇮🇷",
};

export function LanguageSwitcher({
  variant = "select",
  className,
  selectClassName,
  selectId = "language-switcher",
}: LanguageSwitcherProps) {
  const t = useTranslations("languageSwitcher");
  const currentLocale = useLocale() as SupportedLocale;
  const router = useRouter();
  const pathname = usePathname();
  const [isPending, startTransition] = useTransition();

  function applyLocale(locale: SupportedLocale): void {
    if (locale === currentLocale) return;

    startTransition(() => {
      router.replace(pathname, { locale });
    });
  }

  if (variant === "buttons") {
    return (
      <div role="group" aria-label={t("ariaLabel")} className={className}>
        {SUPPORTED_LOCALES.map((locale) => (
          <button
            key={locale}
            type="button"
            lang={locale}
            disabled={isPending}
            aria-current={locale === currentLocale ? "true" : undefined}
            onClick={() => applyLocale(locale)}
            className={[
              "rounded px-2 py-1 text-xs font-semibold transition-colors",
              locale === currentLocale
                ? "bg-app-accent text-app-on-accent"
                : "text-app-accent hover:bg-app-subtle",
              isPending ? "cursor-wait opacity-60" : "",
            ]
              .filter(Boolean)
              .join(" ")}
          >
            <span aria-hidden="true">{LOCALE_FLAGS[locale]}</span>{" "}
            {locale.toUpperCase()}
          </button>
        ))}
      </div>
    );
  }

  return (
    <div className={className}>
      <label htmlFor={selectId} className="sr-only">
        {t("ariaLabel")}
      </label>
      <select
        id={selectId}
        value={currentLocale}
        disabled={isPending}
        onChange={(event) => applyLocale(event.target.value as SupportedLocale)}
        aria-label={t("ariaLabel")}
        className={[
          selectClassName ??
            "border-app-border text-app-ink-muted focus:border-app-accent focus:ring-app-accent/20 bg-app-surface rounded-lg border px-2 py-1 text-xs font-medium transition focus:ring-2 focus:outline-none",
          isPending ? "cursor-wait opacity-60" : "cursor-pointer",
        ].join(" ")}
      >
        {SUPPORTED_LOCALES.map((locale) => (
          <option key={locale} value={locale} lang={locale}>
            {LOCALE_FLAGS[locale]} {t(locale)}
          </option>
        ))}
      </select>
    </div>
  );
}
