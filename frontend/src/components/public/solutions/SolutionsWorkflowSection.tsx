"use client";

import { useTranslations } from "next-intl";
import { useId } from "react";

import {
  SectionHeading,
  SiteSection,
} from "@/components/public/site/primitives";

const CONNECTOR_POSITIONS = [
  "-left-8 top-[22%]",
  "-left-8 bottom-[22%]",
  "-right-8 top-[22%]",
  "-right-8 bottom-[22%]",
] as const;

function SmallArrow() {
  return (
    <svg
      className="rtl-mirror text-site-accent h-3 w-4 shrink-0"
      viewBox="0 0 16 12"
      fill="none"
      aria-hidden="true"
    >
      <line
        x1="0"
        y1="6"
        x2="12"
        y2="6"
        stroke="currentColor"
        strokeWidth="1.25"
        strokeOpacity="0.5"
      />
      <path
        d="M9.5 3L13 6L9.5 9"
        stroke="currentColor"
        strokeWidth="1.25"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function CollectDiagram({
  ariaLabel,
  hubLabel,
}: {
  ariaLabel: string;
  hubLabel: string;
}) {
  return (
    <div
      className="mb-3 flex w-full items-center justify-between gap-2 py-2"
      aria-label={ariaLabel}
    >
      <div className="grid shrink-0 grid-cols-2 gap-1.5">
        <div className="border-site-border bg-site-canvas text-site-ink-muted inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap">
          <svg
            className="text-site-accent-ink h-3 w-3 shrink-0"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
            <polyline points="14 2 14 8 20 8" />
          </svg>
          <span>PDFs</span>
        </div>
        <div className="border-site-border bg-site-canvas text-site-ink-muted inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap">
          <svg
            className="text-site-accent-ink h-3 w-3 shrink-0"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
          </svg>
          <span>Drive</span>
        </div>
        <div className="border-site-border bg-site-canvas text-site-ink-muted inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap">
          <svg
            className="text-site-accent-ink h-3 w-3 shrink-0"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
            <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
          </svg>
          <span>Wikis</span>
        </div>
        <div className="border-site-border bg-site-canvas text-site-ink-muted inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap">
          <svg
            className="text-site-accent-ink h-3 w-3 shrink-0"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <line x1="17" y1="10" x2="3" y2="10" />
            <line x1="21" y1="6" x2="3" y2="6" />
            <line x1="21" y1="14" x2="3" y2="14" />
            <line x1="17" y1="18" x2="3" y2="18" />
          </svg>
          <span>Docs</span>
        </div>
      </div>

      <svg
        className="rtl-mirror text-site-accent h-8 w-8 shrink-0"
        viewBox="0 0 36 36"
        fill="none"
        aria-hidden="true"
      >
        <path
          d="M2 8 C14 8, 16 18, 30 18"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeOpacity="0.45"
          strokeLinecap="round"
        />
        <path
          d="M2 28 C14 28, 16 18, 30 18"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeOpacity="0.45"
          strokeLinecap="round"
        />
        <path
          d="M26 14 L31 18 L26 22"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>

      <div className="bg-site-accent-soft border-site-accent/25 text-site-accent-ink inline-flex shrink-0 items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] font-semibold whitespace-nowrap">
        <span className="bg-site-accent h-1.5 w-1.5 shrink-0 rounded-full" />
        <span>{hubLabel}</span>
      </div>
    </div>
  );
}

function PrepareDiagram({
  ariaLabel,
  rawLabel,
  structureChunkLabel,
  indexedLabel,
  permissionAwareTitle,
}: {
  ariaLabel: string;
  rawLabel: string;
  structureChunkLabel: string;
  indexedLabel: string;
  permissionAwareTitle: string;
}) {
  return (
    <div
      className="mb-3 flex w-full items-center justify-between gap-1.5 py-2"
      aria-label={ariaLabel}
    >
      <div className="border-site-border bg-site-canvas inline-flex shrink-0 flex-col items-center gap-1 rounded-lg border px-2 py-1.5">
        <svg
          className="text-site-ink-muted h-4 w-4"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
          <polyline points="14 2 14 8 20 8" />
          <line x1="8" y1="13" x2="16" y2="13" />
          <line x1="8" y1="17" x2="13" y2="17" />
        </svg>
        <span className="text-site-ink-subtle text-[9px] leading-none font-medium whitespace-nowrap">
          {rawLabel}
        </span>
      </div>

      <SmallArrow />

      <div className="border-site-accent/20 bg-site-canvas relative flex min-w-0 flex-1 flex-col gap-1 rounded-lg border px-2.5 py-1.5">
        <div className="flex items-center justify-between gap-1.5">
          <span className="text-site-accent-ink truncate text-[9px] leading-none font-semibold whitespace-nowrap">
            {structureChunkLabel}
          </span>
          <span
            className="bg-site-accent-soft border-site-accent/25 text-site-accent inline-flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-full border"
            title={permissionAwareTitle}
          >
            <svg
              className="h-2 w-2"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <rect x="3" y="11" width="18" height="11" rx="2" ry="2" />
              <path d="M7 11V7a5 5 0 0 1 10 0v4" />
            </svg>
          </span>
        </div>
        <div className="flex w-full flex-col gap-1">
          <div className="bg-site-accent/25 h-1.5 w-full rounded-full" />
          <div className="bg-site-accent/40 h-1.5 w-4/5 rounded-full" />
          <div className="bg-site-accent/25 h-1.5 w-11/12 rounded-full" />
        </div>
      </div>

      <SmallArrow />

      <div className="bg-site-accent-soft border-site-accent/25 inline-flex shrink-0 flex-col items-center gap-1 rounded-lg border px-2 py-1.5">
        <svg
          className="text-site-accent h-4 w-4"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <ellipse cx="12" cy="5" rx="9" ry="3" />
          <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3" />
          <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" />
        </svg>
        <span className="text-site-accent-ink text-[9px] leading-none font-semibold whitespace-nowrap">
          {indexedLabel}
        </span>
      </div>
    </div>
  );
}

function AnswerDiagram({
  ariaLabel,
  askLabel,
}: {
  ariaLabel: string;
  askLabel: string;
}) {
  return (
    <div
      className="mb-3 flex w-full items-center justify-between gap-2 py-2"
      aria-label={ariaLabel}
    >
      <div className="border-site-border bg-site-canvas text-site-ink-muted inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-1 text-[10px] font-medium whitespace-nowrap">
        <svg
          className="text-site-accent h-3 w-3 shrink-0"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <circle cx="11" cy="11" r="8" />
          <line x1="21" y1="21" x2="16.65" y2="16.65" />
        </svg>
        <span>{askLabel}</span>
      </div>

      <SmallArrow />

      <div className="bg-site-accent-soft border-site-accent/20 flex min-w-0 flex-1 flex-col gap-1 rounded-lg border px-2.5 py-1.5">
        <div className="flex items-center gap-1">
          <span className="bg-site-ink-subtle/40 h-1.5 w-14 rounded-full" />
          <span className="bg-site-surface border-site-accent/25 text-site-accent inline-flex items-center rounded border px-1 text-[8px] leading-tight font-semibold">
            [1]
          </span>
        </div>
        <div className="flex items-center gap-1">
          <span className="bg-site-ink-subtle/40 h-1.5 w-10 rounded-full" />
          <span className="bg-site-surface border-site-accent/25 text-site-accent inline-flex items-center rounded border px-1 text-[8px] leading-tight font-semibold">
            [2]
          </span>
        </div>
      </div>

      <SmallArrow />

      <div className="border-site-border bg-site-canvas relative inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border">
        <svg
          className="text-site-ink-muted h-4 w-4"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
          <polyline points="14 2 14 8 20 8" />
        </svg>
        <span className="bg-site-accent text-site-on-accent border-site-surface absolute -top-1 -right-1 inline-flex h-3.5 w-3.5 items-center justify-center rounded-full border">
          <svg
            className="h-2 w-2"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="3"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <polyline points="20 6 9 17 4 12" />
          </svg>
        </span>
      </div>
    </div>
  );
}

function ImproveDiagram({
  ariaLabel,
  qualityLabel,
  refinedLabel,
}: {
  ariaLabel: string;
  qualityLabel: string;
  refinedLabel: string;
}) {
  return (
    <div
      className="mb-3 flex w-full items-center justify-between gap-2 py-2"
      aria-label={ariaLabel}
    >
      <div className="border-site-border bg-site-canvas inline-flex shrink-0 items-center gap-2 rounded-lg border px-2.5 py-1.5">
        <svg
          className="text-site-accent h-3.5 w-5 shrink-0"
          viewBox="0 0 20 14"
          fill="none"
          aria-hidden="true"
        >
          <polyline
            points="1 12 6 8 11 10 19 2"
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
          <circle cx="19" cy="2" r="1.75" fill="currentColor" />
        </svg>
        <span className="text-site-ink-muted text-[11px] font-medium whitespace-nowrap">
          {qualityLabel}
        </span>
        <span className="bg-site-accent-soft text-site-accent rounded px-1.5 py-0.5 text-[10px] font-semibold whitespace-nowrap">
          98%
        </span>
      </div>

      <svg
        className="rtl-mirror text-site-accent h-5 w-8 shrink-0"
        viewBox="0 0 32 20"
        fill="none"
        aria-hidden="true"
      >
        <path
          d="M2 14 C10 3, 22 3, 28 11"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeOpacity="0.65"
          strokeLinecap="round"
        />
        <path
          d="M24.5 11.5 L29 11.5 L28.5 7"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>

      <div className="bg-site-accent-soft border-site-accent/25 text-site-accent-ink inline-flex shrink-0 items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] font-semibold whitespace-nowrap">
        <span className="bg-site-accent h-1.5 w-1.5 shrink-0 rounded-full" />
        <span>{refinedLabel}</span>
      </div>
    </div>
  );
}

/**
 * Solutions workflow section featuring the 4-stage Continuous Improvement Cycle
 * (Collect -> Prepare -> Answer -> Improve) from the Stitch public site redesign.
 */
export function SolutionsWorkflowSection() {
  const t = useTranslations("public.solutions.workflowStrip");
  const uid = useId();
  const arcCollect = `${uid}-arc-collect`;
  const arcPrepare = `${uid}-arc-prepare`;
  const arcAnswer = `${uid}-arc-answer`;
  const arcImprove = `${uid}-arc-improve`;

  return (
    <SiteSection
      labelledBy="solutions-workflow-title"
      className="bg-site-surface border-site-border border-b"
    >
      <SectionHeading
        id="solutions-workflow-title"
        title={t("title")}
        description={t("description")}
      />

      <div className="relative mt-14 rounded-2xl">
        <div className="grid grid-cols-1 items-center gap-10 lg:grid-cols-[1fr_380px_1fr] lg:gap-8">
          {/* Left Column: 01 Collect & 04 Improve */}
          <div className="order-2 flex flex-col justify-between gap-6 lg:order-1 lg:min-h-[380px]">
            <div className="flex flex-col items-start p-4 lg:items-end lg:text-end">
              <CollectDiagram
                ariaLabel={t("collectDiagramAria")}
                hubLabel={t("hubLabel")}
              />
              <div className="mb-2 flex items-center gap-2.5">
                <span className="bg-site-accent-soft text-site-accent-ink border-site-accent/20 inline-flex h-6 w-6 items-center justify-center rounded-full border text-[11px] font-semibold">
                  01
                </span>
                <h3 className="text-site-ink text-base font-semibold">
                  {t("collectTitle")}
                </h3>
                <svg
                  className="text-site-accent-ink h-4 w-4 shrink-0"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                  <polyline points="7 10 12 15 17 10" />
                  <line x1="12" y1="15" x2="12" y2="3" />
                </svg>
              </div>
              <p className="text-site-ink-muted max-w-xs text-sm leading-relaxed">
                {t("collectDesc")}
              </p>
            </div>

            <div className="flex flex-col items-start p-4 lg:items-end lg:text-end">
              <ImproveDiagram
                ariaLabel={t("improveDiagramAria")}
                qualityLabel={t("qualityLabel")}
                refinedLabel={t("refinedLabel")}
              />
              <div className="mb-2 flex items-center gap-2.5">
                <span className="bg-site-accent-soft text-site-accent border-site-accent/20 inline-flex h-6 w-6 items-center justify-center rounded-full border text-[11px] font-semibold">
                  04
                </span>
                <h3 className="text-site-ink text-base font-semibold">
                  {t("improveTitle")}
                </h3>
                <svg
                  className="text-site-accent h-4 w-4 shrink-0"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <polyline points="23 4 23 10 17 10" />
                  <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10" />
                </svg>
              </div>
              <p className="text-site-ink-muted max-w-xs text-sm leading-relaxed">
                {t("improveDesc")}
              </p>
            </div>
          </div>

          {/* Center Column: Continuous Improvement Cycle Diagram */}
          <div className="relative order-1 flex items-center justify-center lg:order-2">
            <div className="relative h-[320px] w-[320px] sm:h-[360px] sm:w-[360px]">
              <svg
                className="h-full w-full"
                viewBox="0 0 400 400"
                fill="none"
                xmlns="http://www.w3.org/2000/svg"
                role="img"
                aria-label={t("cycleDiagramAria")}
              >
                <defs>
                  <path
                    id={arcCollect}
                    d="M 68.0 171.9 A 135 135 0 0 1 158.3 71.6"
                  />
                  <path
                    id={arcPrepare}
                    d="M 241.7 71.6 A 135 135 0 0 1 332.0 171.9"
                  />
                  <path
                    id={arcAnswer}
                    d="M 241.7 328.4 A 135 135 0 0 0 332.0 228.1"
                  />
                  <path
                    id={arcImprove}
                    d="M 68.0 228.1 A 135 135 0 0 0 158.3 328.4"
                  />
                </defs>
                <path
                  d="M 38.6 165.7 A 165 165 0 0 1 149.0 43.1 L 144.4 28.8 L 185.8 65.7 L 172.2 114.4 L 167.6 100.1 A 105 105 0 0 0 97.3 178.2 Z"
                  fill="#312e81"
                />
                <path
                  d="M 234.3 38.6 A 165 165 0 0 1 356.9 149.0 L 371.2 144.4 L 334.3 185.8 L 285.6 172.2 L 299.9 167.6 A 105 105 0 0 0 221.8 97.3 Z"
                  fill="#4338ca"
                />
                <path
                  d="M 361.4 234.3 A 165 165 0 0 1 251.0 356.9 L 255.6 371.2 L 214.2 334.3 L 227.8 285.6 L 232.4 299.9 A 105 105 0 0 0 302.7 221.8 Z"
                  fill="#6366f1"
                />
                <path
                  d="M 165.7 361.4 A 165 165 0 0 1 43.1 251.0 L 28.8 255.6 L 65.7 214.2 L 114.4 227.8 L 100.1 232.4 A 105 105 0 0 0 178.2 302.7 Z"
                  fill="#818cf8"
                />
                <text
                  fill="#ffffff"
                  fontSize="13"
                  fontWeight="600"
                  letterSpacing="0.02em"
                  dominantBaseline="central"
                >
                  <textPath
                    href={`#${arcCollect}`}
                    startOffset="50%"
                    textAnchor="middle"
                  >
                    {t("collectTitle")}
                  </textPath>
                </text>
                <text
                  fill="#ffffff"
                  fontSize="13"
                  fontWeight="600"
                  letterSpacing="0.02em"
                  dominantBaseline="central"
                >
                  <textPath
                    href={`#${arcPrepare}`}
                    startOffset="50%"
                    textAnchor="middle"
                  >
                    {t("prepareTitle")}
                  </textPath>
                </text>
                <text
                  fill="#ffffff"
                  fontSize="13"
                  fontWeight="600"
                  letterSpacing="0.02em"
                  dominantBaseline="central"
                >
                  <textPath
                    href={`#${arcAnswer}`}
                    startOffset="50%"
                    textAnchor="middle"
                  >
                    {t("answerTitle")}
                  </textPath>
                </text>
                <text
                  fill="#ffffff"
                  fontSize="13"
                  fontWeight="600"
                  letterSpacing="0.02em"
                  dominantBaseline="central"
                >
                  <textPath
                    href={`#${arcImprove}`}
                    startOffset="50%"
                    textAnchor="middle"
                  >
                    {t("improveTitle")}
                  </textPath>
                </text>
              </svg>

              <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
                <div className="bg-site-surface border-site-accent/20 flex h-36 w-36 flex-col items-center justify-center rounded-full border px-4 text-center">
                  <span className="bg-site-accent mb-1.5 h-1.5 w-1.5 rounded-full" />
                  <span className="text-site-ink text-sm leading-snug font-semibold">
                    {t("cycleLabel")}
                  </span>
                </div>
              </div>

              {CONNECTOR_POSITIONS.map((position) => (
                <svg
                  key={position}
                  className={`pointer-events-none absolute hidden h-4 w-12 lg:block ${position}`}
                  viewBox="0 0 48 16"
                  fill="none"
                  aria-hidden="true"
                >
                  <line
                    x1="4"
                    y1="8"
                    x2="44"
                    y2="8"
                    stroke="#4338ca"
                    strokeOpacity="0.3"
                    strokeWidth="1.5"
                    strokeDasharray="3 3"
                  />
                  <circle
                    cx="4"
                    cy="8"
                    r="2.5"
                    fill="#4338ca"
                    fillOpacity="0.45"
                  />
                  <circle
                    cx="44"
                    cy="8"
                    r="2.5"
                    fill="#4338ca"
                    fillOpacity="0.45"
                  />
                </svg>
              ))}
            </div>
          </div>

          {/* Right Column: 02 Prepare & 03 Answer */}
          <div className="order-3 flex flex-col justify-between gap-6 lg:min-h-[380px]">
            <div className="flex flex-col items-start p-4">
              <PrepareDiagram
                ariaLabel={t("prepareDiagramAria")}
                rawLabel={t("rawLabel")}
                structureChunkLabel={t("structureChunkLabel")}
                indexedLabel={t("indexedLabel")}
                permissionAwareTitle={t("permissionAwareTitle")}
              />
              <div className="mb-2 flex items-center gap-2.5">
                <span className="bg-site-accent-soft text-site-accent border-site-accent/20 inline-flex h-6 w-6 items-center justify-center rounded-full border text-[11px] font-semibold">
                  02
                </span>
                <h3 className="text-site-ink text-base font-semibold">
                  {t("prepareTitle")}
                </h3>
                <svg
                  className="text-site-accent h-4 w-4 shrink-0"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <polygon points="12 2 2 7 12 12 22 7 12 2" />
                  <polyline points="2 17 12 22 22 17" />
                  <polyline points="2 12 12 17 22 12" />
                </svg>
              </div>
              <p className="text-site-ink-muted max-w-xs text-sm leading-relaxed">
                {t("prepareDesc")}
              </p>
            </div>

            <div className="flex flex-col items-start p-4">
              <AnswerDiagram
                ariaLabel={t("answerDiagramAria")}
                askLabel={t("askLabel")}
              />
              <div className="mb-2 flex items-center gap-2.5">
                <span className="bg-site-accent-soft text-site-accent border-site-accent/20 inline-flex h-6 w-6 items-center justify-center rounded-full border text-[11px] font-semibold">
                  03
                </span>
                <h3 className="text-site-ink text-base font-semibold">
                  {t("answerTitle")}
                </h3>
                <svg
                  className="text-site-accent h-4 w-4 shrink-0"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M22 11.08V12a10 10 0 1 1-5.93-9.14" />
                  <polyline points="22 4 12 14.01 9 11.01" />
                </svg>
              </div>
              <p className="text-site-ink-muted max-w-xs text-sm leading-relaxed">
                {t("answerDesc")}
              </p>
            </div>
          </div>
        </div>
      </div>
    </SiteSection>
  );
}
