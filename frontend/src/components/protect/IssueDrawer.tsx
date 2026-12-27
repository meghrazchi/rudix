"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useFormatter, useTranslations } from "next-intl";

import { IssueTimeline } from "@/components/protect/IssueTimeline";
import { IssueTriage } from "@/components/protect/IssueTriage";
import { Facts as FactGrid } from "@/components/admin/kit/Section";
import { QueryView, SeverityBadge } from "@/components/protect/parts";
import { Badge, Button, Drawer } from "@/components/ui";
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
  return (
    <FactGrid
      columns={3}
      items={[
        {
          label: t("actor"),
          value: issue.actor?.display_name ?? root("common.unknown"),
        },
        { label: t("source"), value: root(`source.${issue.source}`) },
        { label: t("firstSeen"), value: when(issue.first_seen_at) },
        { label: t("lastSeen"), value: when(issue.last_seen_at) },
        { label: t("eventsLabel"), value: format.number(issue.event_count) },
        { label: t("resources"), value: format.number(issue.resource_count) },
        {
          label: t("outOfScope"),
          value: format.number(issue.out_of_scope_resource_count),
        },
      ]}
    />
  );
}

function Resources({ issue }: { issue: AiIssueDetail }) {
  const t = useTranslations("protect.issues");
  return (
    <section>
      <h3 className="mb-2 font-semibold">{t("resources")}</h3>
      <ul className="space-y-1 text-sm">
        {issue.resources.map((item) => (
          <li key={item.document_id} className="flex flex-wrap gap-2">
            <Link
              href={`/documents/${item.document_id}`}
              className="app-focus text-app-accent rounded hover:underline"
            >
              {item.title}
            </Link>
            {item.out_of_scope ? (
              <Badge tone="danger">{t("outOfScopeTag")}</Badge>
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
    <Drawer
      open
      size="lg"
      title={query.data?.title ?? t("issues.issue")}
      onClose={onClose}
    >
      <div className="mb-4 flex gap-2">
        <Button size="sm" disabled={!onPrevious} onClick={onPrevious}>
          {common("previous")}
        </Button>
        <Button size="sm" disabled={!onNext} onClick={onNext}>
          {common("next")}
        </Button>
      </div>
      <QueryView query={query}>
        {(issue) => (
          <div className="space-y-6">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <SeverityBadge severity={issue.severity} />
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
    </Drawer>
  );
}
