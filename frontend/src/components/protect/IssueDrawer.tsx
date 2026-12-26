"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useFormatter, useTranslations } from "next-intl";

import { IssueTimeline } from "@/components/protect/IssueTimeline";
import { IssueTriage } from "@/components/protect/IssueTriage";
import {
  Badge,
  Overlay,
  QueryView,
  SECONDARY_BUTTON,
} from "@/components/protect/ui";
import { getAiIssue } from "@/lib/api/ai-security";
import { protectKeys } from "@/lib/api/protect-keys";
import type { AiIssueDetail } from "@/lib/schemas/ai-security";
import { useEffectivePermissions } from "@/lib/use-permissions";

function Facts({ issue }: { issue: AiIssueDetail }) {
  const t = useTranslations("protect.issues");
  const root = useTranslations("protect");
  const format = useFormatter();
  const when = (value: string) =>
    format.dateTime(new Date(value), {
      dateStyle: "medium",
      timeStyle: "short",
    });
  const facts: [string, string][] = [
    [t("actor"), issue.actor?.display_name ?? root("common.unknown")],
    [t("source"), root(`source.${issue.source}`)],
    [t("firstSeen"), when(issue.first_seen_at)],
    [t("lastSeen"), when(issue.last_seen_at)],
    [t("eventsLabel"), format.number(issue.event_count)],
    [t("resources"), format.number(issue.resource_count)],
    [t("outOfScope"), format.number(issue.out_of_scope_resource_count)],
  ];
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm sm:grid-cols-3">
      {facts.map(([label, value]) => (
        <div key={label}>
          <dt className="text-app-ink-muted text-xs">{label}</dt>
          <dd className="font-semibold break-words">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Resources({ issue }: { issue: AiIssueDetail }) {
  const t = useTranslations("protect.issues");
  return (
    <section>
      <h3 className="mb-2 font-bold">{t("resources")}</h3>
      <ul className="space-y-1 text-sm">
        {issue.resources.map((item) => (
          <li key={item.document_id} className="flex flex-wrap gap-2">
            <Link
              href={`/documents/${item.document_id}`}
              className="text-app-accent underline"
            >
              {item.title}
            </Link>
            {item.out_of_scope ? (
              <Badge tone="high">{t("outOfScopeTag")}</Badge>
            ) : null}
          </li>
        ))}
      </ul>
      {issue.hidden_resource_count > 0 ? (
        <p className="text-app-ink-muted mt-1 text-sm">
          {t("hiddenResources", { count: issue.hidden_resource_count })}
        </p>
      ) : null}
    </section>
  );
}

/** One issue. Opening it names the actor, and the backend audits that. */
export function IssueDrawer({
  issueId,
  onPrevious,
  onNext,
  onClose,
}: {
  issueId: string;
  onPrevious?: () => void;
  onNext?: () => void;
  onClose: () => void;
}) {
  const t = useTranslations("protect");
  const common = useTranslations("common");
  const { hasPermission } = useEffectivePermissions();
  const query = useQuery({
    queryKey: protectKeys.issue(issueId),
    queryFn: () => getAiIssue(issueId),
    // Every read is an audit entry: one per opening is enough.
    refetchOnMount: false,
    refetchOnReconnect: false,
  });

  return (
    <Overlay
      drawer
      title={query.data?.title ?? t("issues.issue")}
      onClose={onClose}
    >
      <div className="mb-4 flex gap-2">
        <button
          type="button"
          disabled={!onPrevious}
          onClick={onPrevious}
          className={SECONDARY_BUTTON}
        >
          {common("previous")}
        </button>
        <button
          type="button"
          disabled={!onNext}
          onClick={onNext}
          className={SECONDARY_BUTTON}
        >
          {common("next")}
        </button>
      </div>
      <QueryView query={query}>
        {(issue) => (
          <div className="space-y-6">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <Badge tone={issue.severity}>
                {t(`severity.${issue.severity}`)}
              </Badge>
              <Badge>{t(`status.${issue.status}`)}</Badge>
              <span>{t(`threatHelp.${issue.threat_type}`)}</span>
            </div>
            <Facts issue={issue} />
            <IssueTriage
              issue={issue}
              canManage={hasPermission("ai_security:manage")}
            />
            {issue.resource_count > 0 ? <Resources issue={issue} /> : null}
            <IssueTimeline
              issueId={issueId}
              canViewContent={hasPermission("ai_security:view_content")}
            />
          </div>
        )}
      </QueryView>
    </Overlay>
  );
}
