"use client";

import { ContextualHelpLink } from "@/components/help/ContextualHelpLink";
import { OCR_LANGUAGES } from "@/lib/api/documents";

import type { DetailSectionProps } from "@/components/documents/detail/useDocumentDetail";

/** OCR extraction metadata and OCR quality diagnostics (F232) for PDFs. */
export function DocumentOcrPanels({
  ctl,
  detail,
}: Omit<DetailSectionProps, "currentStatus">) {
  const {
    td,
    capabilities,
    ocrLangOverrideValue,
    setOcrLangOverrideValue,
    ocrLangOverrideOpen,
    setOcrLangOverrideOpen,
    ocrConfigMutation,
    ocrMetadata,
  } = ctl;
  return (
    <>
      {ocrMetadata && detail.file_type === "pdf" ? (
        <div className="border-app-border border-t pt-5">
          <div className="mb-3 flex items-center gap-2">
            <h4 className="text-app-ink text-base font-semibold">
              {td("ocrExtraction")}
            </h4>
            <ContextualHelpLink topic="multilingual" />
          </div>
          <div className="text-app-ink space-y-2 text-sm">
            <div className="flex items-center justify-between gap-3">
              <span className="text-app-ink-muted">{td("ocrRequired")}</span>
              <span className="font-semibold">
                {ocrMetadata.required
                  ? td("errorYes").charAt(0).toUpperCase() +
                    td("errorYes").slice(1)
                  : td("errorNo").charAt(0).toUpperCase() +
                    td("errorNo").slice(1)}
              </span>
            </div>
            <div className="flex items-center justify-between gap-3">
              <span className="text-app-ink-muted">{td("detectionMode")}</span>
              <span className="font-semibold capitalize">
                {ocrMetadata.mode}
              </span>
            </div>
            {ocrMetadata.required ? (
              <>
                <div className="flex items-center justify-between gap-3">
                  <span className="text-app-ink-muted">{td("ocrStatus")}</span>
                  <span
                    className={`font-semibold capitalize ${ocrMetadata.status === "failed" ? "text-app-danger" : ocrMetadata.status === "partial" ? "text-app-warning" : "text-app-success"}`}
                  >
                    {ocrMetadata.status}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-3">
                  <span className="text-app-ink-muted">{td("languages")}</span>
                  <span className="font-semibold">
                    {ocrMetadata.languages.length > 0
                      ? ocrMetadata.languages.join(", ")
                      : "-"}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-3">
                  <span className="text-app-ink-muted">
                    {td("nativePages")}
                  </span>
                  <span className="font-semibold">
                    {ocrMetadata.nativeTextPages}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-3">
                  <span className="text-app-ink-muted">{td("ocrPages")}</span>
                  <span className="font-semibold">
                    {ocrMetadata.pagesCompleted} / {ocrMetadata.pagesProcessed}
                  </span>
                </div>
                {ocrMetadata.durationMs !== null ? (
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-app-ink-muted">
                      {td("ocrDuration")}
                    </span>
                    <span className="font-semibold">
                      {(ocrMetadata.durationMs / 1000).toFixed(1)}s
                    </span>
                  </div>
                ) : null}
                {ocrMetadata.warnings.length > 0 ? (
                  <div className="border-app-warning/25 bg-app-warning-soft mt-2 rounded-md border px-3 py-2">
                    <p className="text-app-warning mb-1 text-xs font-semibold">
                      {td("ocrWarnings")}
                    </p>
                    <ul className="text-app-warning space-y-1 text-xs">
                      {ocrMetadata.warnings.map((w, i) => (
                        <li key={i}>{w}</li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </>
            ) : (
              <p className="text-app-ink-muted text-xs">
                {td("nativeTextNote")}
              </p>
            )}
          </div>
        </div>
      ) : null}

      {/* OCR quality diagnostics (F232) */}
      {detail.file_type === "pdf" &&
      (detail.ocr_quality_snapshot ||
        detail.ocr_languages_override ||
        capabilities.canOverrideLanguage) ? (
        <div className="border-app-border border-t pt-5">
          <h4 className="text-app-ink mb-3 text-base font-semibold">
            {td("ocrQuality")}
          </h4>
          <div className="text-app-ink space-y-2 text-sm">
            {detail.ocr_languages_override ? (
              <div className="flex items-center justify-between gap-3">
                <span className="text-app-ink-muted">
                  {td("languageOverride")}
                </span>
                <span className="bg-app-accent-soft text-app-accent rounded-md px-2 py-0.5 text-xs font-semibold">
                  {detail.ocr_languages_override}
                </span>
              </div>
            ) : null}
            {detail.ocr_quality_snapshot ? (
              <>
                <div className="flex items-center justify-between gap-3">
                  <span className="text-app-ink-muted">
                    {td("avgConfidence")}
                  </span>
                  <span
                    className={`font-semibold ${
                      (detail.ocr_quality_snapshot.avg_confidence ?? 0) >= 0.7
                        ? "text-app-success"
                        : (detail.ocr_quality_snapshot.avg_confidence ?? 0) >=
                            0.3
                          ? "text-app-warning"
                          : "text-app-danger"
                    }`}
                  >
                    {detail.ocr_quality_snapshot.avg_confidence !== null &&
                    detail.ocr_quality_snapshot.avg_confidence !== undefined
                      ? `${(detail.ocr_quality_snapshot.avg_confidence * 100).toFixed(0)}%`
                      : "-"}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-3">
                  <span className="text-app-ink-muted">
                    {td("languagesUsed")}
                  </span>
                  <span className="font-semibold">
                    {detail.ocr_quality_snapshot.languages.length > 0
                      ? detail.ocr_quality_snapshot.languages.join("+")
                      : "-"}
                  </span>
                </div>
                {detail.ocr_quality_snapshot.pages_failed > 0 ? (
                  <div className="border-app-warning/25 bg-app-warning-soft mt-2 rounded-md border px-3 py-2">
                    <p className="text-app-warning text-xs font-semibold">
                      {detail.ocr_quality_snapshot.pages_failed === 1
                        ? td("pagesFailed", {
                            count: detail.ocr_quality_snapshot.pages_failed,
                          })
                        : td("pagesFailedPlural", {
                            count: detail.ocr_quality_snapshot.pages_failed,
                          })}
                    </p>
                  </div>
                ) : null}
                {(detail.ocr_quality_snapshot.avg_confidence ?? 1) < 0.3 &&
                detail.ocr_quality_snapshot.pages_completed > 0 ? (
                  <div className="border-app-warning/25 bg-app-warning-soft mt-2 rounded-md border px-3 py-2">
                    <p className="text-app-warning text-xs font-semibold">
                      {td("lowConfidence")}
                    </p>
                  </div>
                ) : null}
              </>
            ) : null}
            {capabilities.canOverrideLanguage ? (
              <div className="border-app-border mt-2 border-t pt-2">
                {ocrLangOverrideOpen ? (
                  <div className="flex items-center gap-2">
                    <select
                      value={ocrLangOverrideValue}
                      onChange={(e) => setOcrLangOverrideValue(e.target.value)}
                      aria-label={td("selectOcrLanguage")}
                      className="border-app-border-control bg-app-surface text-app-ink focus:ring-app-accent/20 flex-1 cursor-pointer rounded border px-2 py-1 text-xs font-medium outline-none focus:ring-1"
                    >
                      <option value="">{td("clearOverride")}</option>
                      {OCR_LANGUAGES.map((l) => (
                        <option key={l.code} value={l.code}>
                          {l.label}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      disabled={ocrConfigMutation.isPending}
                      onClick={() => {
                        ocrConfigMutation.mutate({
                          ocr_languages: ocrLangOverrideValue
                            ? [ocrLangOverrideValue]
                            : null,
                        });
                      }}
                      className="bg-app-accent text-app-on-accent hover:bg-app-accent-hover rounded px-2 py-1 text-xs font-semibold disabled:opacity-50"
                    >
                      {ocrConfigMutation.isPending ? td("saving") : td("save")}
                    </button>
                    <button
                      type="button"
                      onClick={() => setOcrLangOverrideOpen(false)}
                      className="border-app-border text-app-ink-muted hover:bg-app-subtle rounded border px-2 py-1 text-xs font-medium"
                    >
                      {td("cancel")}
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => {
                      setOcrLangOverrideValue("");
                      setOcrLangOverrideOpen(true);
                    }}
                    className="text-app-accent text-xs font-semibold hover:underline"
                  >
                    {td("setOcrLanguage")}
                  </button>
                )}
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
    </>
  );
}
