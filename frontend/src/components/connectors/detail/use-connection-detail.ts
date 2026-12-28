"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { isActiveRun } from "@/components/connectors/detail/connection-format";
import {
  disconnectConnector,
  getConnectorConnection,
  refreshConnectorCredential,
} from "@/lib/api/connectors";
import {
  getSyncRun,
  listSyncJobs,
  listSyncRuns,
  retrySyncRun,
  triggerFullResync,
  triggerSyncNow,
  type SyncRunsListResponse,
} from "@/lib/api/connector-sync";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";

export const CONNECTIONS_HREF = "/admin/sources/connectors";

const RUN_LIMIT = 20;
const RUNS_POLL_MS = 4000;
const ACTIVE_RUN_POLL_MS = 2000;

/** The connection with its schedule and runs, polled while a sync runs. */
export function useConnectionData(connectionId: string) {
  const queryClient = useQueryClient();
  const connection = useQuery({
    queryKey: queryKeys.connectorConnection(connectionId),
    queryFn: () => getConnectorConnection(connectionId),
  });
  const jobs = useQuery({
    queryKey: queryKeys.connectorSyncJobs(connectionId),
    queryFn: () => listSyncJobs(connectionId),
  });
  const runsInterval = useRealtimeAwareInterval(
    (query: { state: { data?: SyncRunsListResponse } }) =>
      query.state.data?.items.some(isActiveRun) ? RUNS_POLL_MS : false,
  );
  const runsQuery = useQuery({
    queryKey: queryKeys.connectorSyncRuns(connectionId),
    queryFn: () => listSyncRuns(connectionId, RUN_LIMIT),
    refetchInterval: runsInterval,
    refetchIntervalInBackground: false,
  });

  const jobItems = jobs.data?.items ?? [];
  // A disabled schedule was removed, but "Sync now" may still run it.
  const job =
    jobItems.find((item) => item.status === "active") ??
    jobItems.find((item) => item.status !== "disabled");
  const runs = runsQuery.data?.items ?? [];
  const activeRun = runs.find(isActiveRun);
  const activeRunId = activeRun?.id ?? "";

  // The single run is polled more often than the list: item counts change
  // inside a running sync without a realtime event (R07-07).
  const activeRunInterval = useRealtimeAwareInterval(ACTIVE_RUN_POLL_MS, {
    covered: false,
  });
  const activeRunQuery = useQuery({
    queryKey: queryKeys.connectorSyncRun(activeRunId),
    queryFn: () => getSyncRun(activeRunId),
    enabled: activeRunId !== "",
    refetchInterval: activeRunInterval,
    refetchIntervalInBackground: false,
  });

  // Keep following the run after it stops being active: the list poll can report
  // the final status before the detail poll does, and the log must record it.
  const [followedRunId, setFollowedRunId] = useState("");
  if (activeRunId && activeRunId !== followedRunId) {
    setFollowedRunId(activeRunId);
  }
  const liveRun = activeRun
    ? (activeRunQuery.data ?? activeRun)
    : runs.find((run) => run.id === followedRunId);

  // A finished sync changes the document count and the last sync date.
  const wasActive = useRef(false);
  useEffect(() => {
    if (wasActive.current && !activeRunId) {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.connectorConnection(connectionId),
      });
    }
    wasActive.current = Boolean(activeRunId);
  }, [activeRunId, connectionId, queryClient]);

  return {
    connection,
    jobs: jobItems,
    jobsQuery: jobs,
    job,
    syncJobId: (job ?? jobItems[0])?.id,
    runs,
    runsQuery,
    activeRun,
    liveRun,
  };
}

/** Everything an admin can do with the connection, with one shared error. */
export function useConnectionActions(
  connectionId: string,
  jobId: string | undefined,
) {
  const router = useRouter();
  const t = useTranslations("connectors.detail.confirm");
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);

  const connectionKey = queryKeys.connectorConnection(connectionId);
  const runsKey = queryKeys.connectorSyncRuns(connectionId);
  const reload = (...keys: (readonly unknown[])[]) => {
    setError(null);
    keys.forEach(
      (queryKey) => void queryClient.invalidateQueries({ queryKey }),
    );
  };
  const onError = (cause: unknown) => setError(getApiErrorMessage(cause));

  const sync = useMutation({
    mutationFn: () => triggerSyncNow(connectionId, jobId),
    onSuccess: () => reload(runsKey),
    onError,
  });
  const fullResync = useMutation({
    mutationFn: () => triggerFullResync(connectionId, jobId),
    onSuccess: () => reload(runsKey),
    onError,
  });
  const reconnect = useMutation({
    mutationFn: () => refreshConnectorCredential(connectionId),
    onSuccess: () => reload(connectionKey),
    onError,
  });
  const retry = useMutation({
    mutationFn: (runId: string) => retrySyncRun(runId),
    onSuccess: () => reload(runsKey, connectionKey),
    onError,
  });
  const disconnect = useMutation({
    mutationFn: () => disconnectConnector(connectionId),
    onSuccess: (result) => {
      reload(queryKeys.connectorConnections, connectionKey);
      // Stay here, so that the admin reads what is left to do.
      if (result.remote_revoke_failed) setError(t("revokeFailed"));
      else router.push(CONNECTIONS_HREF);
    },
    onError,
  });

  return {
    error,
    sync,
    fullResync,
    reconnect,
    retry,
    disconnect,
  };
}

export type ConnectionActions = ReturnType<typeof useConnectionActions>;
