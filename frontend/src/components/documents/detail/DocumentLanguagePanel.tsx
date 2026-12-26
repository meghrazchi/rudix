"use client";

import { ContextualHelpLink } from "@/components/help/ContextualHelpLink";
import { UPLOAD_LANGUAGES } from "@/lib/api/documents";

import type { DetailSectionProps } from "@/components/documents/detail/useDocumentDetail";

/** Detected language, confidence, source, and the admin language override. */
export function DocumentLanguagePanel({
  ctl,
  detail,
}: Omit<DetailSectionProps, "currentStatus">) {
  const {
    td,
    capabilities,
    langOverrideValue,
    setLangOverrideValue,
    langOverrideOpen,
    setLangOverrideOpen,
    langOverrideMutation,
  } = ctl;
  return (
    <div className="border-app-border border-t pt-5">
      <div className="mb-3 flex items-center gap-2">
        <h4 className="text-app-ink text-base font-semibold">
          {td("languageSection")}
        </h4>
        <ContextualHelpLink topic="multilingual" />
      </div>
      <div className="text-app-ink space-y-2 text-sm">
        <div className="flex items-center justify-between gap-3">
          <span className="text-app-ink-muted">{td("detectedLanguage")}</span>
          <span className="font-semibold">
            {detail.language
              ? (UPLOAD_LANGUAGES.find((l) => l.code === detail.language)
                  ?.label ?? detail.language.toUpperCase())
              : "-"}
          </span>
        </div>
        {detail.language_confidence !== null &&
        detail.language_confidence !== undefined ? (
          <div className="flex items-center justify-between gap-3">
            <span className="text-app-ink-muted">{td("confidence")}</span>
            <span className="font-semibold">
              {(detail.language_confidence * 100).toFixed(0)}%
            </span>
          </div>
        ) : null}
        {detail.language_source ? (
          <div className="flex items-center justify-between gap-3">
            <span className="text-app-ink-muted">{td("source")}</span>
            <span className="bg-app-accent-soft text-app-accent rounded-md px-2 py-0.5 text-xs font-semibold">
              {detail.language_source.replace(/_/g, " ")}
            </span>
          </div>
        ) : null}
        {capabilities.canOverrideLanguage ? (
          <div className="border-app-border mt-2 border-t pt-2">
            {langOverrideOpen ? (
              <div className="flex items-center gap-2">
                <select
                  value={langOverrideValue}
                  onChange={(e) => setLangOverrideValue(e.target.value)}
                  aria-label={td("selectOverrideLanguage")}
                  className="border-app-border-control bg-app-surface text-app-ink focus:ring-app-accent/20 flex-1 cursor-pointer rounded border px-2 py-1 text-xs font-medium outline-none focus:ring-1"
                >
                  <option value="">{td("clearOverride")}</option>
                  {UPLOAD_LANGUAGES.map((l) => (
                    <option key={l.code} value={l.code}>
                      {l.label}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={langOverrideMutation.isPending}
                  onClick={() => {
                    langOverrideMutation.mutate({
                      language: langOverrideValue || null,
                    });
                  }}
                  className="bg-app-accent text-app-on-accent hover:bg-app-accent-hover rounded px-2 py-1 text-xs font-semibold disabled:opacity-50"
                >
                  {langOverrideMutation.isPending ? td("saving") : td("save")}
                </button>
                <button
                  type="button"
                  onClick={() => setLangOverrideOpen(false)}
                  className="border-app-border text-app-ink-muted hover:bg-app-subtle rounded border px-2 py-1 text-xs font-medium"
                >
                  {td("cancel")}
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => {
                  setLangOverrideValue(detail.language ?? "");
                  setLangOverrideOpen(true);
                }}
                className="text-app-accent text-xs font-semibold hover:underline"
              >
                {td("overrideLanguage")}
              </button>
            )}
          </div>
        ) : null}
      </div>
    </div>
  );
}
