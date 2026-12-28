"use client";

import { MessageSquare, RefreshCw } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";

import { ConnectorConflictPanel } from "@/components/connectors/ConnectorConflictPanel";
import { ConnectorPermissionReviewPanel } from "@/components/connectors/ConnectorPermissionReviewPanel";
import {
  firstSyncAt,
  isActiveRun,
  syncState,
  syncStateTone,
} from "@/components/connectors/detail/connection-format";
import { ConnectionSetup } from "@/components/connectors/setup/ConnectionSetup";
import { ConnectionCheck } from "@/components/connectors/detail/ConnectionCheck";
import { ConnectionMenu } from "@/components/connectors/detail/ConnectionMenu";
import { CredentialSection } from "@/components/connectors/detail/CredentialSection";
import { LinkedPeople } from "@/components/connectors/detail/LinkedPeople";
import { ScheduleSection } from "@/components/connectors/detail/ScheduleSection";
import { SyncTab } from "@/components/connectors/detail/SyncTab";
import {
  CONNECTIONS_HREF,
  useConnectionActions,
  useConnectionData,
} from "@/components/connectors/detail/use-connection-detail";
import { useFrequencyLabel } from "@/components/connectors/detail/use-frequency-label";
import { useSyncLog } from "@/components/connectors/detail/use-sync-log";
import { RelativeDate } from "@/components/documents/RelativeDate";
import { StatusText } from "@/components/documents/StatusText";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { DetailTemplate } from "@/components/templates/DetailTemplate";
import { PageContainer } from "@/components/templates/PageContainer";
import { Button } from "@/components/ui/Button";
import { Tabs } from "@/components/ui/Tabs";
import { getConnectorSetup } from "@/lib/api/connector-setup";
import { listSyncConflicts, type SyncJob } from "@/lib/api/connector-sync";
import {
  getPermissionReview,
  type ConnectorConnectionDetail,
} from "@/lib/api/connectors";
import { queryKeys } from "@/lib/api/query";

/** Interval and name of the schedule, its state when off, and how many more. */
function ScheduleFact({
  job,
  more,
}: {
  job: SyncJob | undefined;
  more: number;
}) {
  const t = useTranslations("connectors.detail");
  const frequencyLabel = useFrequencyLabel();
  if (!job) return <>{t("schedule.none")}</>;
  const label = frequencyLabel(job);
  const state =
    job.status === "active"
      ? null
      : t.has(`statuses.${job.status}`)
        ? t(`statuses.${job.status}`)
        : job.status;
  return (
    <>
      {label}
      <span className="text-app-ink-muted block">
        {job.name === label ? null : <bdi>{job.name}</bdi>}
        {state && job.name !== label ? ", " : null}
        {state}
      </span>
      {more > 0 ? (
        <span className="text-app-ink-muted block">
          {t("schedule.more", { count: more })}
        </span>
      ) : null}
    </>
  );
}

function NextSyncFact({ at }: { at: string | null }) {
  const t = useTranslations("connectors.detail.time");
  if (!at) return <>{t("notScheduled")}</>;
  if (new Date(at) <= new Date()) return <>{t("dueNow")}</>;
  return <RelativeDate value={at} />;
}

/** The page for a new key; a source with an OAuth sign-in has none. */
function keySignInHref(
  connection: ConnectorConnectionDetail,
): string | undefined {
  const { auth_type: authType } = connection.provider.capabilities;
  return ["api_token", "service_account"].includes(authType)
    ? `/connectors/new/${encodeURIComponent(connection.provider_key)}?connection=${encodeURIComponent(connection.id)}`
    : undefined;
}

/** One connected source: its state in the header, sync, conflicts, access. */
export function ConnectorConnectionDetailPage({
  connectionId,
}: {
  connectionId: string;
}) {
  const t = useTranslations("connectors.detail");
  const locale = useLocale();
  const data = useConnectionData(connectionId);
  const { job, runs, activeRun } = data;
  const actions = useConnectionActions(connectionId, data.syncJobId);
  const log = useSyncLog(data.liveRun);
  const reviewQuery = useQuery({
    queryKey: queryKeys.connectorPermissionReview(connectionId),
    queryFn: () => getPermissionReview(connectionId),
  });
  const setupQuery = useQuery({
    queryKey: queryKeys.connectorSetup(connectionId),
    queryFn: () => getConnectorSetup(connectionId),
    // Not there while nobody is signed in; the page works without it.
    retry: false,
  });
  const conflictsQuery = useQuery({
    queryKey: queryKeys.connectorConflicts(connectionId, "open"),
    queryFn: () => listSyncConflicts(connectionId, "open", 50),
  });

  if (data.connection.isLoading) {
    return (
      <PageContainer>
        <LoadingState title={t("loading")} />
      </PageContainer>
    );
  }
  const connection = data.connection.data;
  if (!connection) {
    return (
      <PageContainer>
        <ErrorState
          error={data.connection.error}
          onRetry={() => void data.connection.refetch()}
        />
        <Button href={CONNECTIONS_HREF}>{t("back")}</Button>
      </PageContainer>
    );
  }

  const menu = (
    <ConnectionMenu
      name={connection.display_name}
      reconnectHref={keySignInHref(connection)}
      actions={actions}
    />
  );
  const setup = setupQuery.data;
  const setupPanel = setup ? (
    <ConnectionSetup
      connectionId={connection.id}
      providerKey={connection.provider_key}
      providerName={connection.provider.display_name}
      setup={setup}
    />
  ) : null;
  if (setup && !(setup.confirmed && setup.complete)) {
    return (
      <DetailTemplate
        title={connection.display_name}
        back={{ href: CONNECTIONS_HREF, label: t("back") }}
        actions={menu}
      >
        {actions.error ? (
          <p role="alert" className="text-app-danger text-sm">
            {actions.error}
          </p>
        ) : null}
        {setupPanel}
      </DetailTemplate>
    );
  }

  const state = syncState({
    connectionStatus: connection.status,
    credentialStatus: connection.diagnostics?.credential_status ?? null,
    activeRun,
    latestRun: runs[0],
    job,
  });
  const lastSync =
    connection.last_sync_at ??
    runs.find((run) => run.status === "completed")?.completed_at;

  return (
    <DetailTemplate
      title={connection.display_name}
      description={[
        connection.provider.display_name,
        connection.external_account_id,
      ]
        .filter(Boolean)
        .join(", ")}
      back={{ href: CONNECTIONS_HREF, label: t("back") }}
      actions={
        <>
          <Button
            href={`/chat?connection_id=${encodeURIComponent(connection.id)}&scope_mode=connectors`}
            icon={<MessageSquare aria-hidden="true" className="h-4 w-4" />}
          >
            {t("actions.askInChat")}
          </Button>
          <Button
            variant="primary"
            icon={<RefreshCw aria-hidden="true" className="h-4 w-4" />}
            loading={actions.sync.isPending || Boolean(activeRun)}
            onClick={() => actions.sync.mutate()}
          >
            {activeRun
              ? t("actions.syncing")
              : actions.sync.isPending
                ? t("actions.starting")
                : t("actions.syncNow")}
          </Button>
          {menu}
        </>
      }
      facts={[
        {
          label: t("stats.syncStatus"),
          value: (
            <StatusText
              label={t(`syncStates.${state}`)}
              tone={syncStateTone(state)}
            />
          ),
        },
        {
          label: t("stats.indexedItems"),
          value: connection.indexed_document_count.toLocaleString(locale),
        },
        {
          label: t("stats.lastSync"),
          value: lastSync ? <RelativeDate value={lastSync} /> : t("time.never"),
        },
        {
          label: t("stats.nextSync"),
          value: <NextSyncFact at={firstSyncAt(data.jobs, runs)} />,
        },
        {
          label: t("stats.schedule"),
          value: (
            <ScheduleFact
              job={job}
              more={
                data.jobs.filter(
                  (other) => other.status === "active" && other.id !== job?.id,
                ).length
              }
            />
          ),
        },
      ]}
    >
      {actions.error ? (
        <p role="alert" className="text-app-danger text-sm">
          {actions.error}
        </p>
      ) : null}
      {connection.error_message ? (
        <StatusText tone="warning" label={connection.error_message} />
      ) : null}
      {reviewQuery.data?.is_confirmed === false ? (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <StatusText tone="warning" label={t("permissions.blockedNotice")} />
          <Button size="sm" href="?tab=access">
            {t("permissions.reviewAction")}
          </Button>
        </div>
      ) : null}
      <Tabs
        label={t("tabsLabel")}
        tabs={[
          {
            id: "sync",
            label: t("tabs.sync"),
            content: (
              <SyncTab
                runs={runs}
                activeRun={
                  data.liveRun && isActiveRun(data.liveRun)
                    ? data.liveRun
                    : undefined
                }
                removedJobIds={
                  new Set(
                    data.jobs
                      .filter((other) => other.status === "disabled")
                      .map((other) => other.id),
                  )
                }
                schedules={
                  <ScheduleSection
                    connectionId={connection.id}
                    jobs={data.jobs}
                    runs={runs}
                    isLoading={data.jobsQuery.isLoading}
                    error={data.jobsQuery.error}
                    onReload={() => void data.jobsQuery.refetch()}
                    isBlocked={
                      reviewQuery.data?.is_confirmed === false ||
                      connection.status !== "active"
                    }
                    isSyncing={Boolean(activeRun)}
                  />
                }
                isLoading={data.runsQuery.isLoading}
                error={data.runsQuery.error}
                onReload={() => void data.runsQuery.refetch()}
                isRetrying={actions.retry.isPending}
                onRetry={actions.retry.mutate}
                log={log}
              />
            ),
          },
          {
            id: "conflicts",
            label: t("tabs.conflicts"),
            count: conflictsQuery.data?.total || undefined,
            content: <ConnectorConflictPanel connectionId={connection.id} />,
          },
          ...(setupPanel
            ? [
                {
                  id: "settings",
                  label: t("tabs.settings"),
                  content: setupPanel,
                },
              ]
            : []),
          {
            id: "access",
            label: t("tabs.access"),
            content: (
              <div className="max-w-3xl space-y-8">
                <ConnectorPermissionReviewPanel connectionId={connection.id} />
                <LinkedPeople connectionId={connection.id} />
                <ConnectionCheck connectionId={connection.id} />
                <CredentialSection diagnostics={connection.diagnostics} />
              </div>
            ),
          },
        ]}
      />
    </DetailTemplate>
  );
}
