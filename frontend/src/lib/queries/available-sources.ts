import { queryOptions } from "@tanstack/react-query";

import { listAvailableConnectorConnections } from "@/lib/api/connectors";
import { queryKeys } from "@/lib/api/query";

/** Sources the signed-in person may ask in; shared by sidebar, list and chat. */
export const availableSourcesQuery = queryOptions({
  queryKey: [...queryKeys.connectorConnections, "chat-picker"],
  queryFn: () => listAvailableConnectorConnections(),
  staleTime: 5 * 60_000,
});
