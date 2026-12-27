"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import { CookiePreferencesModal } from "@/components/consent/CookiePreferencesModal";
import { useConsentContext } from "@/components/consent/ConsentProvider";
import { Button } from "@/components/ui/Button";

export function CookieConsentBanner() {
  const t = useTranslations("cookieConsent");
  const {
    isLoaded,
    hasResponded,
    preferencesOpen,
    acceptAll,
    rejectNonEssential,
    openPreferences,
    closePreferences,
    decisions,
    updateDecisions,
  } = useConsentContext();

  if (!isLoaded || hasResponded) return null;

  return (
    <>
      <div
        role="dialog"
        aria-label={t("bannerLabel")}
        className="border-app-border bg-app-surface text-app-ink fixed inset-x-0 bottom-0 z-50 border-t px-4 py-4 text-sm shadow-lg sm:px-6"
      >
        <div className="mx-auto flex max-w-7xl flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex-1">
            <p className="font-semibold">{t("title")}</p>
            <p className="text-app-ink-muted mt-1">
              {t("description")}{" "}
              <Link
                href="/legal/cookies"
                className="app-focus text-app-accent rounded font-medium underline underline-offset-2"
              >
                {t("cookiePolicyLink")}
              </Link>
            </p>
          </div>
          {/* Same look for both answers: refusing is as easy as accepting. */}
          <div className="flex shrink-0 flex-wrap gap-2">
            <Button variant="ghost" onClick={openPreferences}>
              {t("customize")}
            </Button>
            <Button onClick={rejectNonEssential}>
              {t("rejectNonEssential")}
            </Button>
            <Button onClick={acceptAll}>{t("acceptAll")}</Button>
          </div>
        </div>
      </div>

      <CookiePreferencesModal
        isOpen={preferencesOpen}
        decisions={decisions}
        onClose={closePreferences}
        onAcceptAll={acceptAll}
        onRejectNonEssential={rejectNonEssential}
        onSave={updateDecisions}
      />
    </>
  );
}
