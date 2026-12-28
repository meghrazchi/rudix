"use client";

import { Plus } from "lucide-react";
import { useTranslations } from "next-intl";

import { CollectionDetailDrawer } from "@/components/collections/CollectionDetailDrawer";
import {
  CollectionDialog,
  DEFAULT_FORM,
} from "@/components/collections/CollectionDialog";
import { CollectionsFilterBar } from "@/components/collections/CollectionsFilterBar";
import { CollectionsTable } from "@/components/collections/CollectionsTable";
import { emptyRuleSet } from "@/components/collections/DynamicRuleBuilder";
import {
  useCollectionsPage,
  type CollectionsPageController,
} from "@/components/collections/useCollectionsPage";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { ListTemplate } from "@/components/templates/ListTemplate";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  extractRequestIdFromError,
  isEndpointNotFoundError,
} from "@/lib/forbidden";

export { AssignCollectionsDialog } from "@/components/collections/AssignCollectionsDialog";

function NewCollectionButton({ ctl }: { ctl: CollectionsPageController }) {
  if (!ctl.capabilities.canCreate) return null;
  return (
    <Button
      variant="primary"
      icon={<Plus aria-hidden="true" className="h-4 w-4" />}
      onClick={ctl.openCreate}
    >
      {ctl.tc("newCollectionButton")}
    </Button>
  );
}

function ListContent({ ctl }: { ctl: CollectionsPageController }) {
  const { tc, collectionsQuery } = ctl;
  if (!ctl.collectionsEnabled) {
    return (
      <EmptyState
        title={tc("collectionsNotAvailableTitle")}
        description={tc("collectionsNotAvailableDesc")}
      />
    );
  }
  if (ctl.isLoading) {
    return <LoadingState title={tc("loadingCollectionsTitle")} />;
  }
  if (ctl.isError) {
    if (isEndpointNotFoundError(collectionsQuery.error)) {
      return (
        <EmptyState
          title={tc("apiNotDeployedTitle")}
          description={tc("apiNotDeployedDesc")}
        />
      );
    }
    return ctl.listForbidden ? (
      <ForbiddenState
        compact
        title={tc("listForbiddenTitle")}
        description={tc("listForbiddenDesc")}
        requestId={extractRequestIdFromError(collectionsQuery.error)}
      />
    ) : (
      <ErrorState
        error={collectionsQuery.error}
        description={getApiErrorMessage(collectionsQuery.error)}
        onRetry={() => void collectionsQuery.refetch()}
      />
    );
  }
  if (ctl.visibleCollections.length === 0) {
    return ctl.isFiltered ? (
      <EmptyState
        title={tc("noMatchTitle")}
        action={
          <Button onClick={ctl.clearFilters}>{tc("clearFilters")}</Button>
        }
      />
    ) : (
      <EmptyState
        title={tc("noCollectionsYetTitle")}
        description={tc("noCollectionsYetDesc")}
        action={<NewCollectionButton ctl={ctl} />}
      />
    );
  }
  return <CollectionsTable ctl={ctl} />;
}

/** Create or edit form, drawer and delete question. */
function Overlays({ ctl }: { ctl: CollectionsPageController }) {
  const { tc, selectedCollectionId, dialogMode, pendingDelete } = ctl;
  return (
    <>
      {selectedCollectionId ? (
        <CollectionDetailDrawer
          key={selectedCollectionId}
          collectionId={selectedCollectionId}
          capabilities={ctl.capabilities}
          isCovered={dialogMode !== null}
          onClose={() => ctl.setSelectedCollectionId(null)}
          onEdit={ctl.openEdit}
        />
      ) : null}
      {dialogMode === "create" ? (
        <CollectionDialog
          title={tc("dialogTitleNew")}
          initial={DEFAULT_FORM}
          saving={ctl.createMutation.isPending}
          saveError={ctl.dialogSaveError}
          onSave={ctl.handleCreateSave}
          onClose={ctl.closeDialog}
        />
      ) : dialogMode !== null ? (
        <CollectionDialog
          title={tc("dialogTitleEdit")}
          initial={{
            name: dialogMode.collection.name,
            description: dialogMode.collection.description ?? "",
            access_policy: dialogMode.collection.access_policy,
            is_dynamic: dialogMode.collection.is_dynamic,
            rule_schema: dialogMode.collection.rule_schema ?? emptyRuleSet(),
          }}
          saving={ctl.updateMutation.isPending}
          saveError={ctl.dialogSaveError}
          onSave={ctl.handleEditSave}
          onClose={ctl.closeDialog}
        />
      ) : null}
      {pendingDelete ? (
        <ConfirmDialog
          open
          title={tc("deleteTitle")}
          description={tc("deleteConfirm", { name: pendingDelete.name })}
          confirmLabel={tc("deleteAriaLabel")}
          onClose={() => ctl.setPendingDelete(null)}
          onConfirm={() => {
            ctl.setPendingDelete(null);
            ctl.deleteMutation.mutate(pendingDelete.collection_id);
          }}
        />
      ) : null}
    </>
  );
}

export function CollectionsPage() {
  const t = useTranslations("nav.items.collections");
  const ctl = useCollectionsPage();
  const { tc } = ctl;
  const isListEmpty = ctl.showGrid && ctl.allCollections.length === 0;
  const summary = [
    tc("summaryCollections", { n: ctl.total }),
    tc("docCountLabel", { n: ctl.totalDocs }),
    ctl.indexedDocs < ctl.totalDocs
      ? tc("drawerIndexedCount", { n: ctl.indexedDocs })
      : null,
    ctl.restrictedCount > 0
      ? tc("summaryRestricted", { n: ctl.restrictedCount })
      : null,
  ].filter((part): part is string => part !== null);

  return (
    <ListTemplate
      title={t("label")}
      description={t("description")}
      actions={
        // An empty list carries the button itself.
        isListEmpty && !ctl.isFiltered ? null : (
          <NewCollectionButton ctl={ctl} />
        )
      }
      summary={
        ctl.showGrid && !isListEmpty ? (
          <p className="text-app-ink-muted flex flex-wrap gap-x-4 gap-y-1 text-sm">
            {summary.map((part) => (
              <span key={part}>{part}</span>
            ))}
          </p>
        ) : null
      }
      overlay={<Overlays ctl={ctl} />}
    >
      <section className="space-y-4">
        {ctl.collectionsEnabled && (!isListEmpty || ctl.isFiltered) ? (
          <CollectionsFilterBar ctl={ctl} />
        ) : null}
        {ctl.actionFeedback ? (
          <p role="status" className="text-app-ink text-sm">
            {ctl.actionFeedback}
            {ctl.actionRequestId
              ? ` ${tc("traceIdSuffix", { id: ctl.actionRequestId })}`
              : ""}
          </p>
        ) : null}
        <ListContent ctl={ctl} />
      </section>
    </ListTemplate>
  );
}
