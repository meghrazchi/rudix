"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { X } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { Switch } from "@/components/ui/Switch";
import { useOverlayFocus } from "@/lib/use-overlay-focus";
import type { ConsentDecisions } from "@/lib/consent";
import { publicEnv } from "@/lib/public-env";

type CookiePreferencesModalProps = {
  isOpen: boolean;
  decisions: ConsentDecisions;
  onClose: () => void;
  onAcceptAll: () => void;
  onRejectNonEssential: () => void;
  onSave: (partial: Partial<ConsentDecisions>) => void;
};

export function CookiePreferencesModal({
  isOpen,
  decisions,
  onClose,
  onAcceptAll,
  onRejectNonEssential,
  onSave,
}: CookiePreferencesModalProps) {
  const t = useTranslations("cookieConsent");
  const containerRef = useRef<HTMLElement | null>(null);

  const [localDecisions, setLocalDecisions] =
    useState<ConsentDecisions>(decisions);

  useOverlayFocus({
    isOpen,
    containerRef,
    onClose,
    autofocusSelector: "[data-overlay-autofocus='true']",
    lockBodyScroll: true,
  });

  if (!isOpen) return null;

  const gaId = publicEnv("NEXT_PUBLIC_GA_ID", process.env.NEXT_PUBLIC_GA_ID);
  const analyticsConfigured = Boolean(gaId && gaId.trim().length > 0);

  // Not the shared Dialog: public pages show this too and do not carry the
  // texts of the application.
  return (
    <div className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center p-4">
      <div
        className="absolute inset-0"
        data-testid="overlay-backdrop"
        aria-hidden="true"
        onClick={onClose}
      />
      <section
        ref={containerRef as React.RefObject<HTMLElement>}
        role="dialog"
        aria-modal="true"
        aria-labelledby="consent-modal-title"
        className="bg-app-surface text-app-ink relative flex max-h-[85vh] w-full max-w-lg flex-col rounded-xl text-sm shadow-xl"
      >
        <div className="flex items-start justify-between gap-4 px-6 pt-5 pb-4">
          <h2 id="consent-modal-title" className="text-lg font-semibold">
            {t("preferencesTitle")}
          </h2>
          <button
            type="button"
            onClick={onClose}
            data-overlay-autofocus="true"
            aria-label={t("close")}
            className="app-focus text-app-ink-subtle hover:bg-app-muted rounded-lg p-2"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 pb-6">
          <p className="text-app-ink-muted">
            {t("preferencesDescription")}{" "}
            <Link
              href="/legal/cookies"
              className="app-focus text-app-accent rounded font-medium underline underline-offset-2"
            >
              {t("cookiePolicyLink")}
            </Link>
          </p>
          <div className="flex items-start justify-between gap-4">
            <div>
              <p>{t("categories.necessary.title")}</p>
              <p className="text-app-ink-subtle mt-0.5">
                {t("categories.necessary.description")}
              </p>
            </div>
            <p className="text-app-ink-muted shrink-0">{t("alwaysOn")}</p>
          </div>
          <Switch
            label={t("categories.functional.title")}
            description={t("categories.functional.description")}
            checked={localDecisions.functional}
            onCheckedChange={(functional) =>
              setLocalDecisions((d) => ({ ...d, functional }))
            }
          />
          {analyticsConfigured ? (
            <Switch
              label={t("categories.analytics.title")}
              description={t("categories.analytics.description")}
              checked={localDecisions.analytics}
              onCheckedChange={(analytics) =>
                setLocalDecisions((d) => ({ ...d, analytics }))
              }
            />
          ) : null}
        </div>

        <div className="border-app-border flex flex-wrap justify-end gap-2 border-t px-6 py-4">
          <Button onClick={onRejectNonEssential}>
            {t("rejectNonEssential")}
          </Button>
          <Button onClick={onAcceptAll}>{t("acceptAll")}</Button>
          <Button variant="primary" onClick={() => onSave(localDecisions)}>
            {t("savePreferences")}
          </Button>
        </div>
      </section>
    </div>
  );
}
