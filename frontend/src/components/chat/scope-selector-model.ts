export type SourceScopeMode =
  | "all"
  | "collection"
  | "documents"
  | "connectors"
  | "none";

export type RootChip = {
  id: string;
  label: string;
};

export type ScopeCollection = {
  collection_id: string;
  name: string;
  description?: string | null;
};

export type ScopeDocument = {
  document_id: string;
  filename: string;
  chunk_count: number;
  updated_at?: string | null;
};

export type ScopeConnectorConnection = {
  id: string;
  display_name: string;
  provider_key?: string;
  auth_config?: Record<string, unknown>;
  provider?: { display_name: string } | null;
  provider_label?: string;
  rootChips?: RootChip[];
};

export type ScopeLabels = {
  triggerAriaLabel: string;
  scopeAllDocuments: string;
  scopeCollection: string;
  scopeConnectors: string;
  /** Leave out when the answer always needs documents. */
  scopeNoRag?: string;
  selectDocuments: string;
  documentSearchPlaceholder: string;
  selectCollections: string;
  selectConnectors: string;
  loadingDocuments: string;
  loadingCollections: string;
  loadingConnectors: string;
  noDocumentsAvailable: string;
  noDocumentsMatch: string;
  noCollections: string;
  noConnectors: string;
  documentSelected: string;
  documentSelect: string;
  allDocumentsHint: string;
  cancel: string;
  apply: string;
};

/** Count and load-more state of a server-paged scope list. */
export type ScopeListPaging = {
  total: number | null;
  hasMore: boolean;
  isLoadingMore: boolean;
  onLoadMore: () => void;
};

function formatConnectorSourceRoots(
  providerKey: string,
  authConfig: Record<string, unknown>,
): string[] {
  const rawValues =
    providerKey === "confluence"
      ? authConfig.space_keys
      : providerKey === "google_drive"
        ? [
            ...(Array.isArray(authConfig.folder_ids)
              ? authConfig.folder_ids
              : []),
            ...(Array.isArray(authConfig.drive_ids)
              ? authConfig.drive_ids
              : []),
          ]
        : [];

  if (!Array.isArray(rawValues)) {
    return [];
  }

  return rawValues
    .map((value) => String(value).trim())
    .filter((value) => value.length > 0);
}

export function buildConnectorRootChips(
  connection: ScopeConnectorConnection,
): RootChip[] {
  if (connection.rootChips) {
    return connection.rootChips;
  }
  if (!connection.provider_key) {
    return [];
  }
  return formatConnectorSourceRoots(
    connection.provider_key,
    connection.auth_config ?? {},
  ).map((root) => ({
    id: `${connection.id}:${root}`,
    label: root,
  }));
}
