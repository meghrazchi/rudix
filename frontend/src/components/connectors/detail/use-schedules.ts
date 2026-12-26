"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import {
  createSyncJob,
  updateSyncJobStatus,
  type SyncJob,
  type SyncJobStatus,
} from "@/lib/api/connector-sync";
import { queryKeys } from "@/lib/api/query";

export type ScheduleValues = { name: string; minutes: number };

/** The new schedule exists, but the one it replaces is still there. */
export class OldScheduleKeptError extends Error {}

/** Creates, replaces and switches the schedules of one connection. */
export function useScheduleActions(connectionId: string) {
  const queryClient = useQueryClient();
  const onSettled = () =>
    queryClient.invalidateQueries({
      queryKey: queryKeys.connectorSyncJobs(connectionId),
    });
  const create = ({ name, minutes }: ScheduleValues, replaces?: SyncJob) =>
    createSyncJob(connectionId, {
      name,
      schedule: { type: "interval", interval_minutes: minutes },
      external_source_id: replaces?.external_source_id ?? null,
      collection_id: replaces?.collection_id ?? null,
    });

  const setStatus = useMutation({
    mutationFn: (change: { jobId: string; status: SyncJobStatus }) =>
      updateSyncJobStatus(connectionId, change.jobId, change.status),
    onSettled,
  });
  // The API cannot change the interval of a schedule, so a changed schedule is
  // a new one. It is created first: a failure never leaves the source without.
  const save = useMutation({
    mutationFn: async (change: { values: ScheduleValues; job?: SyncJob }) => {
      await create(change.values, change.job);
      if (!change.job) return;
      try {
        await updateSyncJobStatus(connectionId, change.job.id, "disabled");
      } catch {
        throw new OldScheduleKeptError();
      }
    },
    onSettled,
  });
  return { setStatus, save };
}

export type ScheduleActions = ReturnType<typeof useScheduleActions>;
