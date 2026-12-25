"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  getGovernancePolicy,
  updateGovernancePolicy,
  type GovernancePolicyResponse,
  type GovernancePolicyUpdateRequest,
} from "@/lib/api/admin-governance";
import { queryKeys } from "@/lib/api/query";

/** Limits and permissions of agents, shared by the tabs of the agents page. */
export function useGovernance() {
  return useQuery({
    queryKey: queryKeys.admin.governance,
    queryFn: () => getGovernancePolicy(),
  });
}

/**
 * Saves a part of the policy. Send only the fields of your form: the server
 * keeps the others, so two tabs cannot undo each other.
 */
export function useSaveGovernance(onSaved: () => void) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (change: Partial<GovernancePolicyUpdateRequest>) =>
      updateGovernancePolicy({
        side_effect_warning_acknowledged: false,
        cloud_fallback_warning_acknowledged: false,
        ...change,
      }),
    onSuccess: (response) => {
      queryClient.setQueryData<GovernancePolicyResponse>(
        queryKeys.admin.governance,
        (previous) =>
          previous && {
            ...previous,
            policy: response.policy,
            warnings: response.warnings,
            policy_updated_at: response.updated_at,
            policy_updated_by_user_id: response.updated_by_user_id,
          },
      );
      void queryClient.invalidateQueries({
        queryKey: queryKeys.admin.agentPolicy,
      });
      onSaved();
    },
  });
}
