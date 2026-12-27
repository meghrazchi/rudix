"use client";

import { Copy, Download, Info } from "lucide-react";
import Image from "next/image";
import { useMemo, useState } from "react";
import { useTranslations } from "next-intl";
import { useQuery } from "@tanstack/react-query";
import { getSharedSession } from "@/lib/api/shares";
import { getApiErrorMessage } from "@/lib/api/errors";
import { isForbiddenError } from "@/lib/forbidden";
import { CitationMarkerChip } from "@/components/chat/ChatCitationChips";
import { CitationPreviewDrawer } from "@/components/chat/DocumentPreviewModal";
import { AnswerText } from "@/components/chat/rich-answer/AnswerText";
import { LoadingState } from "@/components/states/LoadingState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { EmptyState } from "@/components/states/EmptyState";
import {
  turnsFromMessages,
  formatTranscriptAsMarkdown,
  downloadMarkdown,
  sanitizeFilename,
  copyToClipboard,
} from "@/lib/export-utils";
import type { ChatCitationResponse } from "@/lib/api/chat";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";

type Props = {
  token: string;
};

function formatDate(value: string): string {
  try {
    return new Date(value).toLocaleString();
  } catch {
    return value;
  }
}

function getFileTypeLabel(filename: string | null | undefined): string {
  if (!filename) return "FILE";
  return filename.slice(filename.lastIndexOf(".") + 1).toUpperCase();
}

function getFileTypeColorClass(filename: string | null | undefined): string {
  if (!filename) return "text-app-ink";
  const ext = filename.slice(filename.lastIndexOf(".") + 1).toLowerCase();
  if (ext === "pdf") return "text-app-accent";
  if (["md", "txt", "doc", "docx"].includes(ext)) return "text-app-success";
  if (["xlsx", "xls", "csv"].includes(ext)) return "text-app-warning";
  return "text-app-ink";
}

function freshnessLabel(
  citation: ChatCitationResponse,
  t: (key: string) => string,
): { label: string; className: string } | null {
  const trust = citation.source_trust_status ?? null;
  if (!trust) {
    return null;
  }
  if (trust === "stale") {
    return {
      label: t("trustPanel.badge.stale"),
      className:
        "rounded-md bg-app-warning-soft px-1.5 py-0.5 text-xs font-semibold text-app-warning",
    };
  }
  if (trust === "revoked") {
    return {
      label: t("trustPanel.badge.revoked"),
      className:
        "rounded-md bg-app-danger-soft px-1.5 py-0.5 text-xs font-semibold text-app-danger",
    };
  }
  if (trust === "deleted") {
    return {
      label: t("trustPanel.badge.deleted"),
      className:
        "rounded bg-app-muted px-1.5 py-0.5 text-xs font-semibold text-app-ink-muted",
    };
  }
  return null;
}

function CitationCard({
  citation,
  onClick,
}: {
  citation: ChatCitationResponse;
  onClick?: () => void;
}) {
  const t = useTranslations("chat");
  const providerLabel =
    citation.source_provider_label ?? citation.source_provider ?? null;
  const sourceTitle =
    citation.source_title ?? citation.filename ?? t("share.page.document");
  const sourceSection = citation.source_section ?? null;
  const trustStatus = citation.source_trust_status ?? null;
  const freshness = freshnessLabel(citation, t);
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={!onClick}
      className="border-app-border-control bg-app-surface hover:bg-app-subtle focus-visible:ring-app-accent disabled:hover:bg-app-surface flex w-full items-start gap-2 rounded-lg border p-2 text-start transition-colors focus-visible:ring-2 focus-visible:outline-none disabled:cursor-default"
    >
      <div className="min-w-0 overflow-hidden">
        <div className="mb-0.5 flex flex-wrap items-center gap-1">
          <p
            className={`text-xs font-semibold ${getFileTypeColorClass(citation.filename)}`}
          >
            {providerLabel
              ? providerLabel.toUpperCase()
              : getFileTypeLabel(citation.filename)}
          </p>
          {trustStatus ? (
            <span className="bg-app-subtle text-app-ink-muted rounded-md px-1.5 py-0.5 text-xs font-semibold">
              {trustStatus}
            </span>
          ) : null}
          {freshness ? (
            <span className={freshness.className}>{freshness.label}</span>
          ) : null}
        </div>
        <p
          className="text-app-ink truncate text-xs font-semibold"
          title={sourceTitle}
        >
          {sourceTitle}
        </p>
        {citation.source_key ? (
          <p
            className="text-app-ink-muted truncate font-mono text-xs"
            title={citation.source_key}
          >
            {citation.source_key}
          </p>
        ) : null}
        {sourceSection ? (
          <p
            className="text-app-ink-muted truncate text-xs"
            title={sourceSection}
          >
            {sourceSection}
          </p>
        ) : null}
        {citation.page_number != null && (
          <p className="text-app-ink-muted text-xs">
            {t("share.page.pageN", { page: citation.page_number })}
          </p>
        )}
        {citation.text_snippet && (
          <p className="text-app-ink mt-0.5 line-clamp-2 text-xs">
            {citation.text_snippet}
          </p>
        )}
      </div>
    </button>
  );
}

export function SharedSessionPage({ token }: Props) {
  const t = useTranslations("chat.share.page");
  const [previewCitationSet, setPreviewCitationSet] = useState<{
    citations: ChatCitationResponse[];
    initialIndex: number;
  } | null>(null);
  const sharedQuery = useQuery({
    queryKey: ["chat", "shared", token],
    queryFn: () => getSharedSession(token),
    retry: false,
  });

  const openPreview = (
    citations: ChatCitationResponse[],
    citation: ChatCitationResponse,
  ) => {
    const siblings = citations.filter(
      (c) => c.document_id === citation.document_id,
    );
    // `citation` comes from `citations`, so it is always one of its siblings.
    setPreviewCitationSet({
      citations: siblings,
      initialIndex: siblings.indexOf(citation),
    });
  };

  const turns = useMemo(
    () => turnsFromMessages(sharedQuery.data?.messages ?? []),
    [sharedQuery.data?.messages],
  );

  if (sharedQuery.isLoading) {
    return (
      <section className="px-4 py-8">
        <LoadingState title={t("loadingSession")} />
      </section>
    );
  }

  if (sharedQuery.isError) {
    if (isForbiddenError(sharedQuery.error)) {
      return (
        <section className="px-4 py-8">
          <ForbiddenState
            title={t("accessDenied")}
            description={t("sessionForbidden")}
            compact={false}
          />
        </section>
      );
    }
    return (
      <section className="px-4 py-8">
        <ErrorState
          title={t("notFound")}
          error={sharedQuery.error}
          description={getApiErrorMessage(sharedQuery.error)}
        />
      </section>
    );
  }

  const data = sharedQuery.data;
  if (!data) return null;

  const sessionTitle = data.title?.trim() || t("sessionFallbackTitle");

  function handleDownload() {
    const md = formatTranscriptAsMarkdown(turns, sessionTitle);
    downloadMarkdown(md, `${sanitizeFilename(sessionTitle)}.md`);
  }

  async function handleCopyAll() {
    const md = formatTranscriptAsMarkdown(turns, sessionTitle);
    await copyToClipboard(md);
  }

  return (
    <section className="flex h-full min-h-0 flex-col gap-4 px-4 py-4 lg:px-8 lg:py-6">
      <PageHeader
        title={sessionTitle}
        description={t("sharedMessages", {
          date: formatDate(data.shared_at),
          count: data.total_messages,
        })}
        actions={
          <>
            <Button
              icon={<Copy aria-hidden="true" className="h-4 w-4" />}
              onClick={() => void handleCopyAll()}
            >
              {t("copyAll")}
            </Button>
            <Button
              variant="primary"
              icon={<Download aria-hidden="true" className="h-4 w-4" />}
              onClick={handleDownload}
            >
              {t("downloadMd")}
            </Button>
          </>
        }
      />

      <div className="border-app-border bg-app-surface min-h-0 flex-1 rounded-lg border">
        <div className="hide-scrollbar h-full overflow-y-auto p-4">
          <p className="text-app-ink-muted mb-4 flex items-start gap-2 text-sm">
            <Info aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" />
            {t("aiNoticeSession")}
          </p>
          {turns.some((turn) =>
            turn.citations.some(
              (citation) =>
                citation.doc_stale_warning ||
                citation.doc_expired_warning ||
                citation.doc_is_excluded_status,
            ),
          ) ? (
            <div className="border-app-warning/25 bg-app-warning-soft text-app-warning mb-4 rounded-lg border px-3 py-2 text-sm">
              {t("staleSession")}
            </div>
          ) : null}

          {turns.length === 0 ? (
            <EmptyState compact title={t("noMessages")} />
          ) : (
            <ul className="space-y-6">
              {turns.map((turn, i) => (
                <li key={`${i}-${turn.created_at}`} className="space-y-3">
                  <div className="flex justify-end">
                    <article className="bg-app-subtle max-w-[80%] rounded-lg px-4 py-3">
                      <p className="sr-only">{t("question")}</p>
                      <p className="text-app-ink text-sm break-words whitespace-pre-wrap">
                        {turn.question}
                      </p>
                    </article>
                  </div>

                  <div className="flex items-start gap-3">
                    <div className="border-app-border bg-app-surface flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border">
                      <Image
                        src="/brand/rudix-mark.svg"
                        alt=""
                        width={18}
                        height={18}
                        aria-hidden="true"
                        className="h-[18px] w-[18px]"
                      />
                    </div>
                    <article className="border-app-border bg-app-subtle max-w-[92%] flex-1 rounded-lg border px-4 py-3">
                      <div className="mb-2 flex items-center justify-between gap-2">
                        <span className="text-app-ink-muted text-xs font-medium">
                          {t("aiAnswer")}
                        </span>
                        <span className="text-app-ink-muted font-mono text-xs">
                          {formatDate(turn.created_at)}
                        </span>
                      </div>
                      <AnswerText
                        text={turn.answer}
                        className="text-app-ink text-sm break-words"
                        citationCount={turn.citations.length}
                        renderCitation={(index) => (
                          <CitationMarkerChip
                            number={index + 1}
                            title={
                              turn.citations[index].source_title ??
                              turn.citations[index].filename ??
                              t("document")
                            }
                            onOpen={() =>
                              openPreview(turn.citations, turn.citations[index])
                            }
                          />
                        )}
                      />
                      {turn.citations.length > 0 && (
                        <div className="mt-3 grid gap-2 sm:grid-cols-2">
                          {turn.citations.map((citation, ci) => (
                            <CitationCard
                              key={`${citation.document_id}:${citation.chunk_id}:${ci}`}
                              citation={citation}
                              onClick={() =>
                                openPreview(turn.citations, citation)
                              }
                            />
                          ))}
                        </div>
                      )}
                    </article>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
      {previewCitationSet ? (
        <CitationPreviewDrawer
          citations={previewCitationSet.citations}
          initialIndex={previewCitationSet.initialIndex}
          onClose={() => setPreviewCitationSet(null)}
        />
      ) : null}
    </section>
  );
}
