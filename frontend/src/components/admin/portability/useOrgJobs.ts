"use client";

import { useQuery } from "@tanstack/react-query";

import { listOrgPortabilityJobs } from "@/lib/api/org-portability";
import { queryKeys } from "@/lib/api/query";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import type { OrgPortabilityJob } from "@/lib/schemas/org-portability";

export const ORG_JOBS_PARAMS = { limit: 25, offset: 0 } as const;

export function orgJobsKey() {
  return [...queryKeys.admin.portabilityJobs({ ...ORG_JOBS_PARAMS }), "org"];
}

const ACTIVE = new Set(["queued", "running"]);

export function isActiveJob(job: OrgPortabilityJob | undefined): boolean {
  return job !== undefined && ACTIVE.has(job.status);
}

/** Jobs list with the 1.7.0 fields; polls every few seconds while a job is active. */
export function useOrgJobs(enabled: boolean) {
  const interval = useRealtimeAwareInterval(4_000, { covered: false });
  return useQuery({
    queryKey: orgJobsKey(),
    queryFn: () => listOrgPortabilityJobs(ORG_JOBS_PARAMS),
    enabled,
    refetchInterval: (query) =>
      query.state.data?.items.some(isActiveJob) ? interval() : false,
    refetchIntervalInBackground: false,
  });
}
