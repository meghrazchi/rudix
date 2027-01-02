"use client";

import { useCallback, useState } from "react";
import { Copy, Download } from "lucide-react";
import { useTranslations } from "next-intl";

import { CitationMarkerChip } from "@/components/chat/ChatCitationChips";
import { CitationPreviewDrawer } from "@/components/chat/DocumentPreviewModal";
import { AnswerText } from "@/components/chat/rich-answer/AnswerText";
import { StatusText } from "@/components/documents/StatusText";
import { Button } from "@/components/ui/Button";
import { reportMarkdown } from "@/components/workspace/tasks/report-text";
import type {
  AgentRunDetailResponse,
  WorkflowReport,
  WorkflowReportSection,
} from "@/lib/api/agent";
import type { ChatCitationResponse } from "@/lib/api/chat";
import {
  copyToClipboard,
  downloadMarkdown,
  sanitizeFilename,
} from "@/lib/export-utils";

type Outcome = {
  report?: WorkflowReport | null;
  citations?: ChatCitationResponse[];
};

/** The report of a workflow run; `null` as long as there is none. */
export function reportOf(run: AgentRunDetailResponse): WorkflowReport | null {
  return (run.outcome as Outcome | null | undefined)?.report ?? null;
}

function useReportTitles() {
  const t = useTranslations("agentWorkspace.report");
  return {
    section: ({ key, title }: WorkflowReportSection) =>
      t.has(`sections.${key}`) ? t(`sections.${key}`) : title,
    source: (citation: ChatCitationResponse, index: number) => {
      const name =
        citation.source_title ??
        citation.filename ??
        t("source", { number: index + 1 });
      return citation.page_number == null
        ? name
        : t("sourcePage", { name, page: citation.page_number });
    },
  };
}

type Titles = ReturnType<typeof useReportTitles>;

function ReportSection({
  section,
  citations,
  titles,
  onOpen,
}: {
  section: WorkflowReportSection;
  citations: ChatCitationResponse[];
  titles: Titles;
  onOpen: (index: number) => void;
}) {
  const t = useTranslations("agentWorkspace.report");
  const { source } = titles;
  return (
    <section>
      <h4 className="text-app-ink text-base font-medium">
        {titles.section(section)}
      </h4>
      {section.not_found ? (
        <p className="text-app-ink-muted mt-1 text-sm">
          {t(section.reason === "no_source" ? "noSource" : "nothingFound")}
        </p>
      ) : (
        <>
          <AnswerText
            text={section.body}
            className="text-app-ink mt-2 max-w-3xl leading-7 break-words"
            citationCount={citations.length}
            sources={section.sentence_sources}
            renderCitation={(index) => (
              <CitationMarkerChip
                number={index + 1}
                title={source(citations[index], index)}
                quote={citations[index].text_snippet}
                onOpen={() => onOpen(index)}
              />
            )}
          />
          {section.confidence?.category === "low" ? (
            <p className="mt-2">
              <StatusText tone="warning" label={t("lowConfidence")} />
            </p>
          ) : null}
        </>
      )}
    </section>
  );
}

function ReportActions({ markdown, name }: { markdown: string; name: string }) {
  const t = useTranslations("agentWorkspace.report");
  const [copied, setCopied] = useState<"copied" | "copyFailed" | null>(null);
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button
        size="sm"
        icon={<Copy aria-hidden="true" className="h-4 w-4" />}
        onClick={() =>
          void copyToClipboard(markdown).then(
            () => setCopied("copied"),
            () => setCopied("copyFailed"),
          )
        }
      >
        {t("copy")}
      </Button>
      <Button
        size="sm"
        icon={<Download aria-hidden="true" className="h-4 w-4" />}
        onClick={() => downloadMarkdown(markdown, `${name}.md`)}
      >
        {t("download")}
      </Button>
      <span role="status" className="text-app-ink-muted text-sm">
        {copied ? t(copied) : null}
      </span>
    </div>
  );
}

/** The result of a workflow run: sections whose statements open their source. */
export function TaskReport({
  run,
  report,
}: {
  run: AgentRunDetailResponse;
  report: WorkflowReport;
}) {
  const t = useTranslations("agentWorkspace.report");
  const titles = useReportTitles();
  const [opened, setOpened] = useState<number | null>(null);
  const open = useCallback((index: number) => setOpened(index), []);
  const citations = (run.outcome as Outcome).citations ?? [];
  const title = run.objective ?? t("title");
  const hasFindings = report.sections.some((section) => !section.not_found);

  return (
    <section aria-label={t("title")} className="space-y-6">
      {hasFindings ? (
        <ReportActions
          name={sanitizeFilename(title)}
          markdown={reportMarkdown(report.sections, citations, {
            title,
            sourcesTitle: t("sources"),
            sectionTitle: titles.section,
            sourceTitle: titles.source,
          })}
        />
      ) : null}
      {report.sections.map((section) => (
        <ReportSection
          key={section.key}
          section={section}
          citations={citations}
          titles={titles}
          onOpen={open}
        />
      ))}
      {citations.length > 0 ? (
        <section>
          <h4 className="text-app-ink text-sm font-medium">{t("sources")}</h4>
          <ol className="mt-2 space-y-1 text-sm">
            {citations.map((citation, index) => (
              <li key={citation.chunk_id} className="flex gap-2">
                <span className="text-app-ink-subtle w-5 shrink-0 text-end">
                  {index + 1}
                </span>
                <button
                  type="button"
                  onClick={() => open(index)}
                  className="app-focus text-app-accent min-w-0 rounded text-start hover:underline"
                >
                  <bdi>{titles.source(citation, index)}</bdi>
                </button>
              </li>
            ))}
          </ol>
        </section>
      ) : null}
      <p className="text-app-ink-subtle max-w-3xl text-sm">
        {t("documentsRead", { count: report.documents.length })}{" "}
        <bdi>{report.documents.map(({ filename }) => filename).join(", ")}</bdi>
        {report.left_out > 0 ? (
          <span className="block">
            {t("leftOut", { count: report.left_out })}
          </span>
        ) : null}
        {report.removed > 0 ? (
          <span className="block">
            {t("removed", { count: report.removed })}
          </span>
        ) : null}
      </p>
      {opened === null ? null : (
        <CitationPreviewDrawer
          citations={citations}
          initialIndex={opened}
          onClose={() => setOpened(null)}
        />
      )}
    </section>
  );
}
