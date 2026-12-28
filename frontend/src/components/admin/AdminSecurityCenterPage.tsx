"use client";

import { useMemo } from "react";
import Link from "next/link";
import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { AdminPage } from "@/components/admin/kit/AdminPage";
import { Notice } from "@/components/admin/kit/Notice";
import { Facts, Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import {
  auditProblems,
  missingAuditKinds,
  securityTodos,
} from "@/components/admin/security/todo";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { Button } from "@/components/ui/Button";
import { listAuditLogs } from "@/lib/api/admin-usage";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  getOrganizationCapabilities,
  getOrganizationSettings,
} from "@/lib/api/organization";
import { queryKeys } from "@/lib/api/query";
import {
  getLoginPolicy,
  getSecurityCapabilities,
  getSecurityPosture,
  getSessions,
} from "@/lib/api/security";
import { getTeamCapabilities, listTeamMembers } from "@/lib/api/team";
import { canViewAdminUsage, resolveUsageDateRange } from "@/lib/dashboard";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";

const AUDIT_LIMIT = 100;

/** What to improve first, then the state of the most important settings. */
export function AdminSecurityCenterPage() {
  const t = useTranslations("adminSecurityCenter");
  const session = useAuthSession().state.session;
  if (!canViewAdminUsage(session?.role)) {
    return (
      <ForbiddenState
        title={t("restricted")}
        description={t("restrictedDescription")}
      />
    );
  }
  return <Overview organizationId={session?.organizationId ?? undefined} />;
}

function Overview({ organizationId }: { organizationId: string | undefined }) {
  const t = useTranslations("adminSecurityCenter");
  const can = useMemo(
    () => ({
      ...getSecurityCapabilities(),
      ...getOrganizationCapabilities(),
      ...getTeamCapabilities(),
    }),
    [],
  );
  const range = useMemo(() => resolveUsageDateRange("30d"), []);

  const policyQuery = useQuery({
    queryKey: ["security-center", "login-policy"],
    queryFn: getLoginPolicy,
    enabled: can.loginPolicyEnabled,
    retry: false,
  });
  const postureQuery = useQuery({
    queryKey: ["security-center", "posture"],
    queryFn: getSecurityPosture,
    enabled: can.postureEnabled,
    retry: false,
  });
  const sessionsQuery = useQuery({
    queryKey: ["security-center", "sessions"],
    queryFn: getSessions,
    enabled: can.sessionsEnabled,
    retry: false,
  });
  const organizationQuery = useQuery({
    queryKey: ["security-center", "organization-settings"],
    queryFn: getOrganizationSettings,
    enabled: can.settingsEnabled,
    retry: false,
  });
  // Counts come from `total` of one-row pages (R07-06), so they are exact.
  const teamQuery = useQuery({
    queryKey: ["security-center", "team-members", "counts"],
    queryFn: async () => {
      const [all, admins, owners] = await Promise.all([
        listTeamMembers({ limit: 1, offset: 0 }),
        listTeamMembers({ limit: 1, offset: 0, role: "admin" }),
        listTeamMembers({ limit: 1, offset: 0, role: "owner" }),
      ]);
      return { total: all.total, admins: admins.total, owners: owners.total };
    },
    enabled: can.listMembersEnabled,
    retry: false,
  });
  const auditFilter = {
    from: range.from,
    to: range.to,
    limit: AUDIT_LIMIT,
    offset: 0,
    organization_id: organizationId,
    result: "all" as const,
  };
  const auditQuery = useQuery({
    queryKey: queryKeys.admin.auditLogs(auditFilter),
    queryFn: () => listAuditLogs(auditFilter),
    retry: false,
  });

  const queries = [
    policyQuery,
    postureQuery,
    sessionsQuery,
    organizationQuery,
    teamQuery,
    auditQuery,
  ];
  const forbidden = queries.find((query) => isForbiddenError(query.error));
  if (forbidden) {
    return (
      <ForbiddenState
        title={t("unavailable")}
        description={t("unavailableDescription")}
        requestId={extractRequestIdFromError(forbidden.error)}
      />
    );
  }

  const failed = queries.filter((query) => query.isError);
  const events = auditQuery.data?.items;
  const todos = securityTodos({
    policy: policyQuery.data,
    posture: postureQuery.data,
    organization: organizationQuery.data,
    audit: events,
  });
  const missingKinds = missingAuditKinds(events ?? []);
  const todoText = (id: string) =>
    id === "audit-control-gaps"
      ? t("warnings.audit-control-gaps.description", {
          controls: missingKinds
            .map((kind) => t(`auditRules.${kind}`))
            .join(", "),
        })
      : t(`warnings.${id}.description`);

  /** Text of one fact: loading, not offered, failed or the value. */
  const fact = <T,>(
    query: UseQueryResult<T>,
    show: (data: T) => React.ReactNode,
  ) =>
    query.data !== undefined
      ? show(query.data)
      : query.isError
        ? t("facts.failed")
        : query.isLoading
          ? t("facts.loading")
          : t("facts.notOffered");

  return (
    <AdminPage page="securityOverview" width="narrow">
      <div className="space-y-12">
        {failed.length > 0 ? (
          <Notice
            tone="danger"
            action={
              <Button
                size="sm"
                onClick={() => failed.forEach((query) => void query.refetch())}
              >
                {t("retry")}
              </Button>
            }
          >
            <p className="font-medium">{t("incomplete")}</p>
            <p className="text-app-ink-muted">
              {getApiErrorMessage(failed[0].error)}
            </p>
          </Notice>
        ) : null}
        <Section title={t("todo.title")}>
          {queries.some((query) => query.isLoading) ? (
            <SkeletonBlock rows={4} />
          ) : todos.length === 0 ? (
            <p className="text-app-ink-muted text-sm">
              {t(failed.length > 0 ? "todo.unknown" : "todo.none")}
            </p>
          ) : (
            <ul className="border-app-border border-t text-sm">
              {todos.map((todo) => (
                <li
                  key={todo.id}
                  className="border-app-border flex items-start justify-between gap-6 border-b py-4"
                >
                  <div>
                    <h3 className="font-medium">
                      <StateText
                        tone={todo.urgent ? "danger" : "warning"}
                        label={t(`warnings.${todo.id}.title`)}
                      />
                    </h3>
                    <p className="text-app-ink-muted ms-4 mt-1">
                      {todoText(todo.id)}
                    </p>
                  </div>
                  {todo.href ? (
                    <Link
                      href={todo.href}
                      aria-label={t("todo.openNamed", {
                        name: t(`warnings.${todo.id}.title`),
                      })}
                      className="app-focus text-app-accent shrink-0 rounded font-medium hover:underline"
                    >
                      {t("todo.open")}
                    </Link>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </Section>
        <Section title={t("facts.title")}>
          <Facts
            columns={3}
            items={[
              {
                label: t("facts.admins"),
                value: fact(teamQuery, (team) => t("facts.adminsValue", team)),
              },
              {
                label: t("facts.sessions"),
                value: fact(sessionsQuery, (sessions) => sessions.length),
              },
              {
                label: t("facts.domains"),
                value: fact(policyQuery, (policy) => {
                  const domains = new Set(
                    [
                      ...policy.domain_allowlist,
                      ...(organizationQuery.data?.allowed_email_domains ?? []),
                    ].map((domain) => domain.trim().toLowerCase()),
                  );
                  return domains.size > 0
                    ? [...domains].join(", ")
                    : t("facts.anyDomain");
                }),
              },
              {
                label: t("facts.retention"),
                value: fact(organizationQuery, (organization) =>
                  organization.retention_days == null
                    ? t("facts.noRetention")
                    : t("facts.days", { count: organization.retention_days }),
                ),
              },
              {
                label: t("facts.events"),
                value: fact(auditQuery, (audit) => {
                  const { failed: failures, severe } = auditProblems(
                    audit.items,
                  );
                  return (
                    <Link
                      href="/admin/security/audit-log"
                      className="app-focus text-app-accent rounded hover:underline"
                    >
                      {t("facts.eventsValue", {
                        count: audit.total ?? audit.items.length,
                        failures,
                        severe,
                      })}
                    </Link>
                  );
                }),
              },
              {
                label: t("facts.checked"),
                value: fact(postureQuery, (posture) => (
                  <When value={posture.last_audit_at} />
                )),
              },
            ]}
          />
        </Section>
      </div>
    </AdminPage>
  );
}
