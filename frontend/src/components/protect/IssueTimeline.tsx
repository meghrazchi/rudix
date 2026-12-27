"use client";

import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useFormatter, useTranslations } from "next-intl";

import { QueryView } from "@/components/protect/parts";
import { Badge, Button } from "@/components/ui";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { getAiIssueTimeline } from "@/lib/api/ai-security";
import { protectKeys } from "@/lib/api/protect-keys";
import { useInfiniteList } from "@/lib/pagination/useInfiniteList";
import type { TimelinePage, TimelineStep } from "@/lib/schemas/ai-security";

const CONTENT_FIELDS = [
  "prompt",
  "answer",
  "tool_arguments",
  "tool_output",
] as const;

function Content({ content }: { content: TimelineStep["content"] }) {
  const t = useTranslations("protect.timeline");
  if (!content) return null;
  return (
    <dl className="mt-2 space-y-2">
      {CONTENT_FIELDS.map((field) =>
        content[field] ? (
          <div key={field}>
            <dt className="text-app-ink-muted text-xs font-semibold">
              {t(`content.${field}`)}
            </dt>
            <dd className="bg-app-subtle max-h-48 overflow-auto rounded-lg p-2 text-sm break-words whitespace-pre-wrap">
              {content[field]}
            </dd>
          </div>
        ) : null,
      )}
      {content.truncated ? (
        <p className="text-app-ink-muted text-xs">{t("truncated")}</p>
      ) : null}
    </dl>
  );
}

function Step({ step }: { step: TimelineStep }) {
  const t = useTranslations("protect.timeline");
  const format = useFormatter();
  // A value of a newer backend shows as it is.
  const word = (group: string, value: string) =>
    t.has(`${group}.${value}`) ? t(`${group}.${value}`) : value;
  const details = [
    step.surface && word("surface", step.surface),
    step.tool_name,
    step.destination_type && word("destination", step.destination_type),
    step.audience_size === null
      ? step.audience_kind && word("audience", step.audience_kind)
      : t("people", { count: step.audience_size }),
    step.document_count > 0 && t("documents", { count: step.document_count }),
    step.sensitive_finding_count > 0 &&
      t("findings", { count: step.sensitive_finding_count }),
  ].filter(Boolean);
  return (
    <li className="border-app-border border-s-2 ps-4">
      <p className="text-app-ink-muted text-xs">
        {format.dateTime(new Date(step.occurred_at), {
          dateStyle: "medium",
          timeStyle: "medium",
        })}
      </p>
      <p className="flex flex-wrap items-center gap-2 text-sm font-semibold">
        {step.available && step.kind
          ? word("kind", step.kind)
          : t("unavailable")}
        {step.outcome && step.outcome !== "succeeded" ? (
          <Badge tone="warning">{word("outcome", step.outcome)}</Badge>
        ) : null}
        {step.tag ? <Badge tone="danger">{word("tag", step.tag)}</Badge> : null}
      </p>
      {details.length > 0 ? (
        <p className="text-sm break-words">{details.join(", ")}</p>
      ) : null}
      {step.documents.length > 0 ? (
        <p className="text-app-ink-muted text-xs break-words">
          {step.documents.map((item) => item.title).join(", ")}
        </p>
      ) : null}
      <Content content={step.content} />
    </li>
  );
}

/** What happened, oldest first. Text loads only when asked for, and is audited. */
export function IssueTimeline({
  issueId,
  canViewContent,
}: {
  issueId: string;
  canViewContent: boolean;
}) {
  const t = useTranslations("protect.timeline");
  const queryClient = useQueryClient();
  const [showContent, setShowContent] = useState(false);
  const list = useInfiniteList<TimelinePage, TimelineStep>({
    queryKey: protectKeys.timeline(issueId, showContent),
    pageSize: 50,
    // Each load of the text is audited, so only a person may cause one.
    refetchOnReconnect: false,
    fetchPage: ({ cursor }) =>
      getAiIssueTimeline(issueId, { includeContent: showContent, cursor }),
  });
  // Prompts and answers do not stay in memory after the panel closes.
  useEffect(
    () => () =>
      queryClient.removeQueries({
        queryKey: protectKeys.timeline(issueId, true),
      }),
    [queryClient, issueId],
  );

  return (
    <section>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">{t("title")}</h3>
        {canViewContent ? (
          <Button
            size="sm"
            aria-pressed={showContent}
            onClick={() => setShowContent(!showContent)}
          >
            {showContent ? t("hideText") : t("showText")}
          </Button>
        ) : null}
      </div>
      {canViewContent ? (
        <p className="text-app-ink-muted mb-3 text-xs">{t("textAudited")}</p>
      ) : null}
      <QueryView query={list.query}>
        {() => (
          <>
            <ol className="space-y-4">
              {list.items.map((step) => (
                <Step key={step.event_id} step={step} />
              ))}
            </ol>
            <LoadMoreFooter
              shown={list.items.length}
              total={null}
              hasMore={list.hasMore}
              isLoadingMore={list.isLoadingMore}
              onLoadMore={list.loadMore}
            />
          </>
        )}
      </QueryView>
    </section>
  );
}
