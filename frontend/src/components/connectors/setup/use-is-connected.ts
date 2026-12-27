import { useQuery } from "@tanstack/react-query";

import { listConnectorConnections } from "@/lib/api/connectors";
import { queryKeys } from "@/lib/api/query";

/** True when the source is connected already, so a second one needs a name. */
export function useIsConnected(providerKey: string): boolean {
  const connections = useQuery({
    queryKey: queryKeys.connectorConnections,
    queryFn: listConnectorConnections,
  });
  return Boolean(
    connections.data?.items.some(
      (connection) => connection.provider_key === providerKey,
    ),
  );
}
