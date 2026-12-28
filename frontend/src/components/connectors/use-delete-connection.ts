"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import {
  deleteConnectorConnection,
  type ConnectorConnectionsListResponse,
} from "@/lib/api/connectors";
import { queryKeys } from "@/lib/api/query";

/** Deletes a connection; the row leaves at once and returns on a failure. */
export function useDeleteConnection() {
  const queryClient = useQueryClient();
  const queryKey = queryKeys.connectorConnections;
  return useMutation({
    mutationFn: (id: string) => deleteConnectorConnection(id),
    onMutate: async (id) => {
      await queryClient.cancelQueries({ queryKey });
      const previous =
        queryClient.getQueryData<ConnectorConnectionsListResponse>(queryKey);
      queryClient.setQueryData<ConnectorConnectionsListResponse>(
        queryKey,
        (current) => {
          if (!current) return current;
          const items = current.items.filter((item) => item.id !== id);
          return { items, total: items.length };
        },
      );
      return { previous };
    },
    onError: (_error, _id, context) => {
      if (context?.previous) {
        queryClient.setQueryData(queryKey, context.previous);
      }
    },
    // Not awaited, so an error shows at once and not after the reload.
    onSettled: () => void queryClient.invalidateQueries({ queryKey }),
  });
}
