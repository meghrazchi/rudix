"use client";

import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import {
  getAdminAutomationSettings,
  listAdminAutomations,
  updateAdminAutomationSettings,
} from "@/lib/api/automations";
import { queryKeys } from "@/lib/api/query";

/** Switches and budget of the organization. */
export function useAutomationSettings() {
  const client = useQueryClient();
  const key = queryKeys.admin.automations("settings");
  const query = useQuery({
    queryKey: key,
    queryFn: getAdminAutomationSettings,
  });
  const update = useMutation({
    mutationFn: updateAdminAutomationSettings,
    onSuccess: (saved) => client.setQueryData(key, saved),
  });
  return { ...query, update };
}

export type AutomationSettingsState = ReturnType<typeof useAutomationSettings>;

/** Automations of all people: names, owners, state and cost. */
export function useAdminAutomations(attention: boolean) {
  const query = useInfiniteQuery({
    queryKey: [...queryKeys.admin.automations("list"), { attention }],
    initialPageParam: "",
    queryFn: ({ pageParam }) =>
      listAdminAutomations({
        needs_attention: attention || undefined,
        cursor: pageParam || undefined,
      }),
    getNextPageParam: (page) => page.next_cursor,
  });
  return {
    ...query,
    rows: query.data?.pages.flatMap((page) => page.items) ?? [],
  };
}
