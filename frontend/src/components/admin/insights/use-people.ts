"use client";

import { useQuery } from "@tanstack/react-query";

import { listTeamMembers } from "@/lib/api/team";
import { queryKeys } from "@/lib/api/query";

const PAGE = { limit: 200 };

/**
 * Names for the user IDs of the usage endpoints. Someone who is not among the
 * first 200 members (or has left) keeps a short ID.
 */
export function usePeople() {
  const members = useQuery({
    queryKey: queryKeys.team.members(PAGE),
    queryFn: () => listTeamMembers(PAGE),
    staleTime: 5 * 60_000,
  });
  const people = (members.data?.items ?? []).flatMap((member) =>
    member.user_id ? [{ id: member.user_id, name: member.name }] : [],
  );
  const names = new Map(people.map(({ id, name }) => [id, name]));
  return {
    people,
    nameOf: (id: string) => names.get(id) ?? id.slice(0, 8),
  };
}
