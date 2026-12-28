"use client";

import { useEffect, useRef, useState } from "react";

import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/states/EmptyState";
import { LoadingState } from "@/components/states/LoadingState";
import type { CollectionListItemResponse } from "@/lib/api/collections";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { PickerSearchInput } from "@/components/pagination/PickerSearchInput";
import type { CollectionSearchList } from "@/components/collections/useCollectionSearchList";

import { accessPolicyLabel } from "@/components/collections/collection-format";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Dialog } from "@/components/ui/Overlay";

// ── Assign collections dialog (exported) ─────────────────────────────────────

export function AssignCollectionsDialog({
  collectionList,
  collectionSearch,
  loadingCollections,
  documentName,
  currentCollectionIds,
  saving,
  saveError,
  onSave,
  onClose,
}: {
  collectionList: CollectionListItemResponse[];
  /** Server-side name search and load more; selections outside the loaded rows are kept. */
  collectionSearch?: CollectionSearchList;
  loadingCollections: boolean;
  documentName: string;
  currentCollectionIds: string[];
  saving: boolean;
  saveError: string | null;
  onSave: (collectionIds: string[]) => void;
  onClose: () => void;
}) {
  const tc = useTranslations("collections.page");
  const tCommon = useTranslations("common");
  const [selected, setSelected] = useState<Set<string>>(
    () => new Set(currentCollectionIds),
  );
  const initializedRef = useRef(false);

  useEffect(() => {
    if (!loadingCollections && !initializedRef.current) {
      initializedRef.current = true;
      setSelected(new Set(currentCollectionIds));
    }
  }, [loadingCollections, currentCollectionIds]);

  function toggle(id: string) {
    setSelected((prev) => {
      const n = new Set(prev);
      if (n.has(id)) {
        n.delete(id);
      } else {
        n.add(id);
      }
      return n;
    });
  }

  return (
    <Dialog
      open
      title={tc("assignTitle")}
      description={documentName}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{tc("cancel")}</Button>
          <Button
            variant="primary"
            disabled={saving || loadingCollections}
            onClick={() => onSave(Array.from(selected))}
          >
            {saving ? tc("saving") : tc("save")}
          </Button>
        </>
      }
    >
      {collectionSearch ? (
        <PickerSearchInput
          className="mb-3"
          value={collectionSearch.search}
          onChange={collectionSearch.setSearch}
          placeholder={tc("filterPlaceholder")}
          ariaLabel={`${tCommon("search")}: ${tc("assignTitle")}`}
        />
      ) : null}

      {loadingCollections ? (
        <LoadingState compact title={tc("loadingCollections")} />
      ) : collectionList.length === 0 ? (
        <EmptyState
          compact
          title={tc("noCollectionsTitle")}
          description={tc("noCollectionsDesc")}
        />
      ) : (
        <ul className="divide-app-border max-h-72 divide-y overflow-auto">
          {collectionList.map((col) => (
            <li key={col.collection_id} className="py-2.5">
              <Checkbox
                label={col.name}
                description={`${tc("docCountLabel", { n: col.document_count })} · ${accessPolicyLabel(col.access_policy, tc)}`}
                checked={selected.has(col.collection_id)}
                onChange={() => toggle(col.collection_id)}
              />
            </li>
          ))}
        </ul>
      )}

      {collectionSearch && !loadingCollections ? (
        <LoadMoreFooter
          shown={collectionList.length}
          total={collectionSearch.total}
          hasMore={collectionSearch.hasMore}
          isLoadingMore={collectionSearch.isLoadingMore}
          onLoadMore={collectionSearch.loadMore}
          searchHint
        />
      ) : null}

      {saveError ? (
        <p role="alert" className="text-app-danger mt-3">
          {saveError}
        </p>
      ) : null}
    </Dialog>
  );
}
