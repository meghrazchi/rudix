"use client";

import { useTranslations } from "next-intl";

export function SkipLink() {
  const t = useTranslations("appShell");
  return (
    <a
      href="#main-content"
      className="focus:text-app-accent focus:ring-app-accent focus:bg-app-surface sr-only focus:not-sr-only focus:fixed focus:start-4 focus:top-4 focus:z-[200] focus:rounded-lg focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:shadow-lg focus:ring-2 focus:outline-none"
    >
      {t("skipToMainContent")}
    </a>
  );
}
