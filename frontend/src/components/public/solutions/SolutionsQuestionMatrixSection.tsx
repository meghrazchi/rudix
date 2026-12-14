"use client";

import { useTranslations } from "next-intl";

import { SiteSection } from "@/components/public/site/primitives";

const MATRIX_ROWS = [
  { key: "singleHop", tone: "accent" },
  { key: "multiHop", tone: "neutral" },
  { key: "structural", tone: "accent" },
  { key: "reasoning", tone: "neutral" },
] as const;

function stripAsciiQuotes(value: string): {
  text: string;
  hasCustomQuotes: boolean;
} {
  const trimmed = value.trim();
  if (trimmed.startsWith('"') && trimmed.endsWith('"') && trimmed.length >= 2) {
    return { text: trimmed.slice(1, -1), hasCustomQuotes: false };
  }
  const hasCustomQuotes =
    trimmed.startsWith("«") ||
    trimmed.startsWith("“") ||
    trimmed.startsWith("„");
  return { text: trimmed, hasCustomQuotes };
}

/**
 * High-clarity Example Question Matrix section from the Stitch public site redesign.
 */
export function SolutionsQuestionMatrixSection() {
  const t = useTranslations("public.solutions.questionMatrix");

  return (
    <SiteSection
      labelledBy="solutions-matrix-title"
      className="bg-site-surface border-site-border border-b"
    >
      <div className="mb-12 max-w-2xl">
        <h2
          id="solutions-matrix-title"
          className="text-site-ink text-3xl leading-[1.15] font-semibold tracking-tight text-balance break-words hyphens-auto sm:text-4xl lg:hyphens-manual"
        >
          {t("heading")}
        </h2>
        <p className="text-site-ink-muted mt-3 text-base leading-relaxed sm:text-[17px]">
          {t("description")}
        </p>
      </div>

      <div className="border-site-border bg-site-surface overflow-x-auto border-y">
        <table className="w-full min-w-[640px] border-collapse text-start">
          <thead>
            <tr className="bg-site-accent-soft/60 border-site-border border-b">
              <th
                scope="col"
                className="text-site-ink-subtle w-44 px-6 py-3.5 text-start text-xs font-medium tracking-wider whitespace-nowrap uppercase"
              >
                {t("complexity")}
              </th>
              <th
                scope="col"
                className="text-site-ink-subtle px-6 py-3.5 text-start text-xs font-medium tracking-wider uppercase"
              >
                {t("sampleQuery")}
              </th>
              <th
                scope="col"
                className="text-site-ink-subtle px-6 py-3.5 text-start text-xs font-medium tracking-wider whitespace-nowrap uppercase"
              >
                {t("retrievalOutput")}
              </th>
            </tr>
          </thead>
          <tbody className="divide-site-border divide-y">
            {MATRIX_ROWS.map((row) => {
              const badgeClass =
                row.tone === "accent"
                  ? "bg-site-accent-soft text-site-accent-ink border-site-accent/15"
                  : "bg-site-muted text-site-ink-muted border-site-border";
              const { text, hasCustomQuotes } = stripAsciiQuotes(
                t(`${row.key}Query`),
              );

              return (
                <tr
                  key={row.key}
                  className="hover:bg-site-canvas transition-colors duration-200"
                >
                  <th scope="row" className="px-6 py-5 text-start align-middle">
                    <span
                      className={`inline-flex items-center rounded-full border px-2.5 py-1 text-[11px] font-semibold tracking-wider whitespace-nowrap uppercase ${badgeClass}`}
                    >
                      {t(`${row.key}Label`)}
                    </span>
                  </th>
                  <td className="text-site-ink px-6 py-5 align-middle text-[15px] leading-snug font-medium">
                    {hasCustomQuotes ? (
                      text
                    ) : (
                      <>
                        <span
                          aria-hidden="true"
                          className="text-site-ink-subtle/60 me-0.5 select-none"
                        >
                          &ldquo;
                        </span>
                        {text}
                        <span
                          aria-hidden="true"
                          className="text-site-ink-subtle/60 ms-0.5 select-none"
                        >
                          &rdquo;
                        </span>
                      </>
                    )}
                  </td>
                  <td className="px-6 py-5 align-middle">
                    <div className="text-site-ink-subtle flex items-center gap-2 text-xs font-medium whitespace-nowrap">
                      <span
                        aria-hidden="true"
                        className="bg-site-success h-1.5 w-1.5 shrink-0 rounded-full"
                      />
                      <span>{t(`${row.key}Output`)}</span>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </SiteSection>
  );
}
