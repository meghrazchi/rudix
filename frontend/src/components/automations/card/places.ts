"use client";

import {
  queryOptions,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";

import type {
  PickerOption,
  PickerSource,
} from "@/components/admin/kit/SearchPicker";
import type { PlaceMode } from "@/components/automations/card/card-schema";
import { getCollection, listCollections } from "@/lib/api/collections";
import { listConnectorConnections } from "@/lib/api/connectors";
import { getDocument, listDocuments } from "@/lib/api/documents";
import { queryKeys } from "@/lib/api/query";
import { availableSourcesQuery } from "@/lib/queries/available-sources";

export type NamedMode = Exclude<PlaceMode, "all">;

const FOUND = 20;

/** Every connection, also those that do not work: only for admins. */
export const allConnectionsQuery = queryOptions({
  queryKey: queryKeys.connectorConnections,
  queryFn: listConnectorConnections,
});

/** Connections the person may choose; the source check needs broken ones too. */
async function connections(
  client: QueryClient,
  everyState: boolean,
): Promise<PickerOption[]> {
  const list = everyState
    ? await client.fetchQuery(allConnectionsQuery)
    : await client.fetchQuery(availableSourcesQuery);
  return list.items.map((item) => ({
    id: item.id,
    name: item.display_name,
    detail: item.provider.display_name,
  }));
}

/** Where the picker of this kind of place looks. */
export function usePlaceSource(
  mode: NamedMode,
  everyState: boolean,
): PickerSource {
  const client = useQueryClient();
  switch (mode) {
    case "collections":
      return {
        key: "automation-collections",
        load: async (search) =>
          (await listCollections({ search, limit: FOUND })).items.map(
            (item) => ({ id: item.collection_id, name: item.name }),
          ),
      };
    case "documents":
      return {
        key: "automation-documents",
        load: async (search) =>
          (await listDocuments({ search, limit: FOUND })).items.map((item) => ({
            id: item.document_id,
            name: item.filename,
          })),
      };
    default:
      return {
        key: `automation-connections-${everyState}`,
        filterHere: true,
        load: () => connections(client, everyState),
      };
  }
}

const placeKey = (mode: NamedMode, id: string) =>
  ["automations", "place", mode, id] as const;

/** Remembers the name of a place that was just chosen. */
export function rememberPlace(
  client: QueryClient,
  mode: NamedMode,
  { id, name }: PickerOption,
): void {
  client.setQueryData(placeKey(mode, id), name);
}

/** Name of a stored ID; null when it is gone or cannot be read any more. */
export function usePlaceName(
  mode: NamedMode,
  id: string,
  everyState: boolean,
): { name: string | null; isLoading: boolean } {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: placeKey(mode, id),
    retry: false,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      if (mode === "collections") return (await getCollection(id)).name;
      if (mode === "documents") return (await getDocument(id)).filename;
      const all = await connections(client, everyState);
      return all.find((item) => item.id === id)?.name ?? null;
    },
  });
  return { name: query.data ?? null, isLoading: query.isLoading };
}
