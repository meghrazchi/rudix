"use client";

import Image from "next/image";
import { useState } from "react";
import { useTranslations } from "next-intl";
import { useQuery } from "@tanstack/react-query";
import { getSharedAnswer } from "@/lib/api/answer-shares";
import type { SharedAnswerCitationResponse } from "@/lib/api/answer-shares";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import { isForbiddenError } from "@/lib/forbidden";
import { CitationMarkerChip } from "@/components/chat/ChatCitationChips";
import { CitationPreviewDrawer } from "@/components/chat/DocumentPreviewModal";
import { AnswerText } from "@/components/chat/rich-answer/AnswerText";
import { LoadingState } from "@/components/states/LoadingState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";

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

// The backend answers 403 both for a missing or wrong share password and for a
// viewer who is not allowed in; only the message tells them apart.
function isSharePasswordError(error: unknown): boolean {
  return (
    isApiClientError(error) &&
    error.status === 403 &&
    /valid password is required/i.test(error.message)
  );
}

const BADGE_BASE = "rounded-md px-1.5 py-0.5 text-xs font-semibold";

const FRESHNESS_BADGES: Record<string, { key: string; tone: string }> = {
  stale: {
    key: "trustPanel.badge.stale",
    tone: "bg-app-warning-soft text-app-warning",
  },
  expired: {
    key: "trustPanel.badge.expired",
    tone: "bg-app-danger-soft text-app-danger",
  },
  archived: {
    key: "share.page.archived",
    tone: "bg-app-muted text-app-ink-muted",
  },
  deprecated: {
    key: "trustPanel.badge.deprecated",
    tone: "bg-app-muted text-app-ink-muted",
  },
  superseded: {
    key: "trustPanel.badge.deprecated",
    tone: "bg-app-muted text-app-ink-muted",
  },
  draft: {
    key: "trustPanel.badge.draft",
    tone: "bg-app-warning-soft text-app-warning",
  },
  needs_review: {
    key: "trustPanel.badge.unreviewed",
    tone: "bg-app-warning-soft text-app-warning",
  },
  unreviewed: {
    key: "trustPanel.badge.unreviewed",
    tone: "bg-app-warning-soft text-app-warning",
  },
};

// The warning reason is one fixed sentence naming every state, so the label
// comes from the trust status.
function freshnessLabel(
  citation: SharedAnswerCitationResponse,
  t: (key: string) => string,
): { label: string; className: string } | null {
  if (!citation.source_freshness_warning) {
    return null;
  }
  const badge =
    FRESHNESS_BADGES[citation.source_trust_status ?? ""] ??
    FRESHNESS_BADGES.stale;
  return { label: t(badge.key), className: `${BADGE_BASE} ${badge.tone}` };
}

function CitationCard({
  citation,
  onClick,
}: {
  citation: SharedAnswerCitationResponse;
  onClick?: () => void;
}) {
  const t = useTranslations("chat");
  const providerLabel = citation.source_provider_label ?? null;
  const sourceTitle =
    citation.source_title ?? citation.filename ?? t("share.page.document");
  const freshness = freshnessLabel(citation, t);
  const clickable = typeof onClick === "function";
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={!clickable}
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
          {citation.source_trust_status ? (
            <span className="bg-app-subtle text-app-ink-muted rounded-md px-1.5 py-0.5 text-xs font-semibold">
              {citation.source_trust_status}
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
        {citation.source_section ? (
          <p className="text-app-ink-muted truncate text-xs">
            {citation.source_section}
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

function PasswordGate({
  token,
  onUnlocked,
}: {
  token: string;
  onUnlocked: (password: string) => void;
}) {
  const t = useTranslations("chat.share.page");
  const [input, setInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!input.trim()) return;
    setLoading(true);
    setError(null);
    try {
      await getSharedAnswer(token, input);
      onUnlocked(input);
    } catch (err: unknown) {
      setError(
        isSharePasswordError(err)
          ? t("wrongPassword")
          : getApiErrorMessage(err),
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="flex min-h-[40vh] items-center justify-center px-4">
      <div className="border-app-border bg-app-surface w-full max-w-sm rounded-lg border p-6">
        <div className="mb-4 flex items-center gap-2">
          <span
            className="material-symbols-outlined text-app-accent text-[22px]"
            aria-hidden="true"
          >
            lock
          </span>
          <h1 className="text-app-ink text-base font-semibold">
            {t("passwordTitle")}
          </h1>
        </div>
        <p className="text-app-ink-muted mb-4 text-xs">{t("passwordBody")}</p>
        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3">
          <input
            type="password"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={t("passwordPlaceholder")}
            autoFocus
            className="border-app-border-control text-app-ink focus:ring-app-accent/20 w-full rounded-lg border px-3 py-2 text-sm outline-none focus:ring-2"
          />
          {error ? <p className="text-app-danger text-xs">{error}</p> : null}
          <button
            type="submit"
            disabled={loading || !input.trim()}
            className="bg-app-accent text-app-on-accent hover:bg-app-accent-hover w-full rounded-lg px-4 py-2 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-60"
          >
            {loading ? t("checking") : t("unlock")}
          </button>
        </form>
      </div>
    </section>
  );
}

export function SharedAnswerPage({ token }: Props) {
  const t = useTranslations("chat.share.page");
  const tp = useTranslations("chat.trustPanel");
  const [previewCitationSet, setPreviewCitationSet] = useState<{
    citations: SharedAnswerCitationResponse[];
    initialIndex: number;
  } | null>(null);
  const [unlockedPassword, setUnlockedPassword] = useState<string | undefined>(
    undefined,
  );
  const [needsPassword, setNeedsPassword] = useState(false);

  const sharedQuery = useQuery({
    queryKey: ["chat", "answer-shared", token, unlockedPassword],
    queryFn: () => getSharedAnswer(token, unlockedPassword),
    retry: false,
    enabled: !needsPassword || unlockedPassword !== undefined,
  });

  if (!needsPassword && isSharePasswordError(sharedQuery.error)) {
    setNeedsPassword(true);
  }

  if (needsPassword && unlockedPassword === undefined) {
    return (
      <PasswordGate
        token={token}
        onUnlocked={(pw) => setUnlockedPassword(pw)}
      />
    );
  }

  if (sharedQuery.isLoading) {
    return (
      <section className="px-4 py-8">
        <LoadingState title={t("loadingAnswer")} />
      </section>
    );
  }

  if (sharedQuery.isError) {
    if (isForbiddenError(sharedQuery.error)) {
      return (
        <section className="px-4 py-8">
          <ForbiddenState
            title={t("accessDenied")}
            description={t("answerForbidden")}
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

  const openPreview = (citation: SharedAnswerCitationResponse) => {
    const siblings = data.citations.filter(
      (item) => item.document_id === citation.document_id,
    );
    setPreviewCitationSet({
      citations: siblings,
      initialIndex: siblings.indexOf(citation),
    });
  };

  return (
    <section className="flex h-full min-h-0 flex-col gap-4 px-4 py-4 lg:px-8 lg:py-6">
      <header className="border-app-border bg-app-surface rounded-lg border px-4 py-4 lg:px-5">
        <div className="flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
          <div className="min-w-0">
            <p className="text-app-ink-muted mb-1 text-xs font-semibold">
              {t("answerHeading")}
            </p>
            <p className="text-app-ink-muted mt-1 text-xs">
              {data.expires_at
                ? t("sharedExpires", {
                    date: formatDate(data.shared_at),
                    expires: formatDate(data.expires_at),
                  })
                : t("shared", { date: formatDate(data.shared_at) })}
            </p>
          </div>
        </div>
      </header>

      <div className="border-app-border bg-app-surface min-h-0 flex-1 rounded-lg border">
        <div className="hide-scrollbar h-full overflow-y-auto p-4">
          <div className="border-app-warning/25 bg-app-warning-soft text-app-warning mb-4 rounded-lg border px-3 py-2 text-xs">
            <span
              className="material-symbols-outlined me-1 align-middle text-[14px]"
              aria-hidden="true"
            >
              info
            </span>
            {t("aiNoticeAnswer")}
          </div>
          {data.citations.some(
            (citation) => citation.source_freshness_warning,
          ) ? (
            <div className="border-app-warning/25 bg-app-warning-soft text-app-warning mb-4 rounded-lg border px-3 py-2 text-xs">
              {t("staleAnswer")}
            </div>
          ) : null}

          <div className="space-y-4">
            {/* Question */}
            {data.question ? (
              <div className="flex justify-end">
                <article className="bg-app-subtle max-w-[80%] rounded-lg px-4 py-3">
                  <p className="sr-only">{t("question")}</p>
                  <p className="text-app-ink text-sm break-words whitespace-pre-wrap">
                    {data.question}
                  </p>
                </article>
              </div>
            ) : null}

            {/* Answer */}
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
                  <span className="bg-app-subtle text-app-success inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-semibold">
                    <span
                      className="material-symbols-outlined text-xs"
                      aria-hidden="true"
                      style={{ fontVariationSettings: "'FILL' 1" }}
                    >
                      check_circle
                    </span>
                    {t("aiAnswer")}
                  </span>
                  {data.confidence_category ? (
                    <span className="bg-app-subtle text-app-ink rounded-md px-2 py-0.5 text-xs font-semibold">
                      {t("confidence", {
                        category: ["low", "medium", "high"].includes(
                          data.confidence_category,
                        )
                          ? tp(
                              `confidence.category.${data.confidence_category}`,
                            )
                          : data.confidence_category,
                      })}
                    </span>
                  ) : null}
                </div>
                <AnswerText
                  text={data.answer}
                  className="text-app-ink text-sm break-words"
                  citationCount={data.citations.length}
                  renderCitation={(index) => {
                    const citation = data.citations[index];
                    return (
                      <CitationMarkerChip
                        number={index + 1}
                        title={
                          citation.source_title ??
                          citation.filename ??
                          t("document")
                        }
                        onOpen={
                          citation.document_id && citation.chunk_id
                            ? () => openPreview(citation)
                            : undefined
                        }
                      />
                    );
                  }}
                />
                {data.citations.length > 0 && (
                  <div className="mt-3 grid grid-cols-2 gap-2">
                    {data.citations.map((citation, ci) => (
                      <CitationCard
                        key={`${citation.document_id}:${citation.chunk_id}:${ci}`}
                        citation={citation}
                        onClick={
                          citation.document_id && citation.chunk_id
                            ? () => openPreview(citation)
                            : undefined
                        }
                      />
                    ))}
                  </div>
                )}
              </article>
            </div>
          </div>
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
