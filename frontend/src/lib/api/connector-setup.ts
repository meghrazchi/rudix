import type { ProviderConfigSchemaField } from "@/lib/api/connector-providers";
import type { components } from "@/lib/api/generated/schema";
import { apiRequest } from "@/lib/api/request";
import type { Overlay } from "@/lib/api/schema-helpers";

type Schemas = components["schemas"];

export type SetupField = Overlay<
  Schemas["SetupFieldResponse"],
  { definition: ProviderConfigSchemaField }
>;

export type ConnectorSetup = Overlay<
  Schemas["ConnectorSetupResponse"],
  { fields: SetupField[] }
>;

export type SelectableSource = Schemas["SelectableSourceResponse"];

export type SelectableSourceList = Schemas["SelectableSourceListResponse"];

export type ConnectorSettingsResult = Schemas["ConnectorSettingsResponse"];

export type ConnectionCheckResult = Schemas["ConnectionCheckResponse"];

export type ConnectionCheckStep = Schemas["CheckStepResponse"];

const base = (connectionId: string) =>
  `/connectors/${encodeURIComponent(connectionId)}`;

export async function getConnectorSetup(
  connectionId: string,
): Promise<ConnectorSetup> {
  return apiRequest<ConnectorSetup>(`${base(connectionId)}/setup`);
}

/** Stores the settings, confirms the warnings and starts the first sync. */
export async function saveConnectorSettings(
  connectionId: string,
  settings: Record<string, unknown>,
): Promise<ConnectorSettingsResult> {
  return apiRequest<ConnectorSettingsResult>(`${base(connectionId)}/setup`, {
    method: "PUT",
    json: { settings },
  });
}

/** Channels, folders or projects the signed-in account can offer. */
export async function listSelectableSources(
  connectionId: string,
  params: { query?: string; cursor?: string | null } = {},
): Promise<SelectableSourceList> {
  const search = new URLSearchParams();
  if (params.query) search.set("query", params.query);
  if (params.cursor) search.set("cursor", params.cursor);
  const suffix = search.size > 0 ? `?${search.toString()}` : "";
  return apiRequest<SelectableSourceList>(
    `${base(connectionId)}/sources${suffix}`,
  );
}

/** Signs in, lists one page and reads one item; stores nothing. */
export async function checkConnection(
  connectionId: string,
): Promise<ConnectionCheckResult> {
  return apiRequest<ConnectionCheckResult>(`${base(connectionId)}/check`, {
    method: "POST",
  });
}
