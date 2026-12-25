"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { useCollectionSearchList } from "@/components/collections/useCollectionSearchList";
import type { SourceScopeMode } from "@/components/chat/SourceScopeSelector";
import type { ChatSourceScopeRequest } from "@/lib/api/chat";
import { listAvailableConnectorConnections } from "@/lib/api/connectors";
import { listDocuments } from "@/lib/api/documents";
import { queryKeys } from "@/lib/api/query";

const DOCUMENT_PARAMS = {
  status: "indexed",
  limit: 30,
  offset: 0,
  sort_by: "updated_at",
  sort_order: "desc",
} as const;

const NOTHING_SELECTED = {
  documents: [] as string[],
  collections: [] as string[],
  connections: [] as string[],
  providerSources: [] as string[],
};

type Selection = typeof NOTHING_SELECTED;

function toggled(ids: string[], id: string): string[] {
  return ids.includes(id) ? ids.filter((other) => other !== id) : [...ids, id];
}

/** Without a selection the task may use everything the person can open. */
function scopePayload(
  mode: SourceScopeMode,
  { documents, collections, connections, providerSources }: Selection,
): { document_ids?: string[]; source_scope?: ChatSourceScopeRequest } {
  if (mode === "documents" && documents.length > 0) {
    return { document_ids: documents };
  }
  if (mode === "collection" && collections.length > 0) {
    return {
      source_scope: { mode: "collections", collection_ids: collections },
    };
  }
  if (
    mode === "connectors" &&
    connections.length + providerSources.length > 0
  ) {
    return {
      source_scope: {
        mode: "connector_sources",
        connection_ids: connections,
        provider_source_ids: providerSources,
      },
    };
  }
  return {};
}

/** Which documents, collections or sources a new task may read. */
export function useTaskScope(onEdited: () => void) {
  const [mode, setMode] = useState<SourceScopeMode>("all");
  const [selection, setSelection] = useState<Selection>(NOTHING_SELECTED);

  const documents = useQuery({
    queryKey: queryKeys.documents.list(DOCUMENT_PARAMS),
    queryFn: () => listDocuments(DOCUMENT_PARAMS),
  });
  // Server-side name search with load more instead of one 200-row page.
  const collections = useCollectionSearchList({
    scope: "workspace-workflow-scope",
  });
  const connections = useQuery({
    queryKey: [...queryKeys.connectorConnections, "workspace-workflow-scope"],
    queryFn: () => listAvailableConnectorConnections(),
  });

  return {
    mode,
    selection,
    documents,
    collections,
    connections,
    payload: scopePayload(mode, selection),
    chooseMode: (next: SourceScopeMode) => {
      setMode(next);
      setSelection((previous) => ({
        documents: next === "documents" ? previous.documents : [],
        collections: next === "collection" ? previous.collections : [],
        connections: next === "connectors" ? previous.connections : [],
        providerSources: next === "connectors" ? previous.providerSources : [],
      }));
      onEdited();
    },
    toggle: (kind: keyof Selection) => (id: string) => {
      setSelection((previous) => ({
        ...previous,
        [kind]: toggled(previous[kind], id),
      }));
      onEdited();
    },
  };
}

export type TaskScope = ReturnType<typeof useTaskScope>;
