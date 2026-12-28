import { apiRequest } from "@/lib/api/request";

import type { components } from "@/lib/api/generated/schema";
import type { Overlay } from "@/lib/api/schema-helpers";

type Schemas = components["schemas"];

export type ConnectorConnectionSummary =
  Schemas["ConnectorConnectionSummaryResponse"];

export type ConnectorDiagnostics = Schemas["ConnectorDiagnosticsResponse"];

export type SourcePermissionSnapshot =
  Schemas["SourcePermissionSnapshotResponse"];

export type ConnectorDiscoveryItem =
  Schemas["ConnectorDiscoveredSourceResponse"];

export type ConnectorDiscoveryResponse =
  Schemas["ConnectorDiscoveredSourceListResponse"];

export type ConnectorConnectionDetail = Overlay<
  Schemas["ConnectorConnectionDetailResponse"],
  {
    diagnostics: ConnectorDiagnostics;
    source_permission_snapshots: SourcePermissionSnapshot[];
  }
>;

export type ScopeWarning = Schemas["ScopeWarningResponse"];

export type PermissionReview = Schemas["PermissionReviewResponse"];

export type ConnectorConnectionsListResponse =
  Schemas["ConnectorConnectionsListResponse"];

export type BeginConnectorOAuthConnectPayload = Schemas["OAuthConnectRequest"];

export type BeginConnectorOAuthConnectResponse =
  Schemas["OAuthConnectResponse"];

export type ConnectorConnection = Schemas["ConnectorConnectionResponse"];

export type ConnectWithKeyPayload = Schemas["KeyConnectRequest"];

export type CreateConnectorConnectionPayload =
  Schemas["CreateConnectorConnectionRequest"];

export async function beginConnectorOAuthConnect(
  payload: BeginConnectorOAuthConnectPayload,
): Promise<BeginConnectorOAuthConnectResponse> {
  return apiRequest<BeginConnectorOAuthConnectResponse>(
    "/connectors/oauth/connect",
    {
      method: "POST",
      json: payload,
    },
  );
}

/** The only two calls that carry a key; it is stored encrypted. */
export async function connectWithKey(
  payload: ConnectWithKeyPayload,
): Promise<ConnectorConnection> {
  return apiRequest<ConnectorConnection>("/connectors/key/connect", {
    method: "POST",
    json: payload,
  });
}

export async function reconnectWithKey(
  connectionId: string,
  payload: Schemas["KeyReconnectRequest"],
): Promise<ConnectorConnection> {
  return apiRequest<ConnectorConnection>(
    `/connectors/${encodeURIComponent(connectionId)}/key`,
    { method: "PUT", json: payload },
  );
}

export async function createConnectorConnection(
  payload: CreateConnectorConnectionPayload,
): Promise<ConnectorConnectionSummary> {
  return apiRequest<ConnectorConnectionSummary>("/connectors/connections", {
    method: "POST",
    json: payload,
  });
}

export async function listConnectorConnections(): Promise<ConnectorConnectionsListResponse> {
  return apiRequest<ConnectorConnectionsListResponse>(
    "/connectors/connections",
  );
}

export async function listAvailableConnectorConnections(): Promise<ConnectorConnectionsListResponse> {
  return apiRequest<ConnectorConnectionsListResponse>("/connectors/available");
}

export async function getConnectorConnection(
  connectionId: string,
): Promise<ConnectorConnectionDetail> {
  return apiRequest<ConnectorConnectionDetail>(
    `/connectors/connections/${encodeURIComponent(connectionId)}`,
  );
}

export async function refreshConnectorCredential(
  connectionId: string,
): Promise<unknown> {
  return apiRequest<unknown>(`/connectors/${connectionId}/refresh`, {
    method: "POST",
  });
}

export async function disconnectConnector(
  connectionId: string,
): Promise<{ remote_revoke_failed?: boolean }> {
  return apiRequest(`/connectors/${connectionId}/disconnect`, {
    method: "POST",
  });
}

export async function deleteConnectorConnection(
  connectionId: string,
): Promise<void> {
  return apiRequest<void>(
    `/connectors/connections/${encodeURIComponent(connectionId)}`,
    { method: "DELETE" },
  );
}

export async function getPermissionReview(
  connectionId: string,
): Promise<PermissionReview> {
  return apiRequest<PermissionReview>(
    `/connectors/${encodeURIComponent(connectionId)}/permission-review`,
  );
}

export async function confirmPermissionReview(
  connectionId: string,
): Promise<PermissionReview> {
  return apiRequest<PermissionReview>(
    `/connectors/${encodeURIComponent(connectionId)}/permission-review/confirm`,
    { method: "POST" },
  );
}

export async function discoverConnectorSources(
  connectionId: string,
  providerKey: string,
  scope: "sites" | "drives" | "libraries" | "folders",
  params?: {
    cursor?: string | null;
    siteId?: string | null;
    driveId?: string | null;
    folderId?: string | null;
    pageSize?: number;
  },
): Promise<ConnectorDiscoveryResponse> {
  const search = new URLSearchParams();
  if (params?.cursor) {
    search.set("cursor", params.cursor);
  }
  if (params?.siteId) {
    search.set("site_id", params.siteId);
  }
  if (params?.driveId) {
    search.set("drive_id", params.driveId);
  }
  if (params?.folderId) {
    search.set("folder_id", params.folderId);
  }
  if (params?.pageSize) {
    search.set("page_size", String(params.pageSize));
  }

  const query = search.toString();
  const suffix = query.length > 0 ? `?${query}` : "";
  return apiRequest<ConnectorDiscoveryResponse>(
    `/connectors/connections/${encodeURIComponent(connectionId)}/providers/${encodeURIComponent(providerKey)}/discover/${scope}${suffix}`,
  );
}
