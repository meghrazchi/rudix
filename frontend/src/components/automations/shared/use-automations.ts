"use client";

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";

import {
  getAutomationGallery,
  listAutomationResults,
  listAutomations,
} from "@/lib/api/automations";
import { queryKeys } from "@/lib/api/query";

export const useAutomationList = () =>
  useQuery({
    queryKey: queryKeys.automations.list,
    queryFn: listAutomations,
  });

export const useAutomationGallery = () =>
  useQuery({
    queryKey: queryKeys.automations.gallery,
    queryFn: getAutomationGallery,
    staleTime: 5 * 60_000,
  });

/** Results, newest first: all, only new ones, or those of one automation. */
export function useAutomationResults({
  unread = false,
  automationId,
}: {
  unread?: boolean;
  automationId?: string;
} = {}) {
  const query = useInfiniteQuery({
    queryKey: queryKeys.automations.results({ unread, automationId }),
    initialPageParam: "",
    queryFn: ({ pageParam }) =>
      listAutomationResults({
        unread: unread || undefined,
        automation_id: automationId,
        cursor: pageParam || undefined,
        limit: automationId ? 10 : 25,
      }),
    getNextPageParam: (page) => page.next_cursor,
  });
  return {
    ...query,
    rows: query.data?.pages.flatMap((page) => page.items) ?? [],
    unreadCount: query.data?.pages[0].unread ?? 0,
  };
}
