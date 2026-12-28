"use client";

import { useTranslations } from "next-intl";

import { SourceScopeSelector } from "@/components/chat/SourceScopeSelector";
import type { TaskScope } from "@/components/workspace/tasks/use-task-scope";

/** The chosen sources in a few words. */
function useScopeSummary({ mode, selection }: TaskScope): string {
  const t = useTranslations("agentWorkspace.scope");
  const connectors =
    selection.connections.length + selection.providerSources.length;
  switch (mode) {
    case "none":
      return t("noRag");
    case "collection":
      return selection.collections.length > 0
        ? t("selectedCollections", { count: selection.collections.length })
        : t("collections");
    case "connectors":
      return connectors > 0
        ? t("selectedConnectors", { count: connectors })
        : t("connectors");
    case "documents":
      return selection.documents.length > 0
        ? t("selectedDocuments", { count: selection.documents.length })
        : t("allDocuments");
    default:
      return t("allDocuments");
  }
}

export function TaskScopePicker({ scope }: { scope: TaskScope }) {
  const t = useTranslations("agentWorkspace");
  const { selection, collections } = scope;
  return (
    <SourceScopeSelector
      triggerLabel={useScopeSummary(scope)}
      labels={{
        triggerAriaLabel: t("scope.selectScope"),
        scopeAllDocuments: t("scope.allDocuments"),
        scopeCollection: t("scope.collection"),
        scopeConnectors: t("scope.connectors"),
        scopeNoRag: t("scope.noRag"),
        selectDocuments: t("scope.files"),
        documentSearchPlaceholder: t("scope.searchDocuments"),
        selectCollections: t("scope.collections"),
        selectConnectors: t("scope.connectors"),
        loadingDocuments: t("scope.loadingDocuments"),
        loadingCollections: t("scope.loadingCollections"),
        loadingConnectors: t("scope.loadingConnectors"),
        noDocumentsAvailable: t("scope.noDocuments"),
        noDocumentsMatch: t("scope.noDocuments"),
        noCollections: t("scope.noCollections"),
        noConnectors: t("scope.noConnectors"),
        documentSelected: t("scope.selected"),
        documentSelect: t("scope.select"),
        allDocumentsHint: t("scope.allHint"),
        cancel: t("cancel"),
        apply: t("apply"),
      }}
      scopeMode={scope.mode}
      onScopeModeChange={scope.chooseMode}
      selectedCollectionIds={selection.collections}
      selectedConnectorConnectionIds={selection.connections}
      selectedProviderSourceIds={selection.providerSources}
      selectedDocumentIds={selection.documents}
      collections={collections.items}
      connectorConnections={scope.connections.data?.items ?? []}
      indexedDocuments={scope.documents.data?.items ?? []}
      isCollectionsLoading={collections.query.isLoading}
      onCollectionSearchQueryChange={collections.setSearch}
      collectionsPaging={{
        total: collections.total,
        hasMore: collections.hasMore,
        isLoadingMore: collections.isLoadingMore,
        onLoadMore: collections.loadMore,
      }}
      isConnectorsLoading={scope.connections.isLoading}
      isDocumentsLoading={scope.documents.isLoading}
      onToggleCollection={scope.toggle("collections")}
      onToggleConnectorConnection={scope.toggle("connections")}
      onToggleProviderSource={scope.toggle("providerSources")}
      onToggleDocument={scope.toggle("documents")}
    />
  );
}
