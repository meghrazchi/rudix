"use client";

import {
  FolderOpen,
  MessageSquare,
  MoreHorizontal,
  Pencil,
  Trash2,
} from "lucide-react";

import type { CollectionsPageController } from "@/components/collections/useCollectionsPage";
import { MenuItem } from "@/components/documents/MenuItem";
import { Popover } from "@/components/ui/Popover";
import type { CollectionListItemResponse } from "@/lib/api/collections";

/** Every action of one collection, in one menu. */
export function CollectionRowMenu({
  ctl,
  collection,
}: {
  ctl: CollectionsPageController;
  collection: CollectionListItemResponse;
}) {
  const { tc, capabilities, deleteMutation } = ctl;
  const id = collection.collection_id;
  return (
    <Popover
      floating
      size="sm"
      label={tc("rowActions", { name: collection.name })}
      icon={<MoreHorizontal aria-hidden="true" className="h-4 w-4" />}
    >
      {(close) => {
        const run = (action: () => void) => () => {
          close();
          action();
        };
        return (
          <div className="w-52 p-1">
            <MenuItem
              icon={<FolderOpen aria-hidden="true" />}
              label={tc("openDetails")}
              onClick={run(() => ctl.setSelectedCollectionId(id))}
            />
            <MenuItem
              icon={<MessageSquare aria-hidden="true" />}
              label={tc("askInChat")}
              href={`/chat?collection_id=${encodeURIComponent(id)}`}
            />
            {capabilities.canEdit ? (
              <MenuItem
                icon={<Pencil aria-hidden="true" />}
                label={tc("editAriaLabel")}
                onClick={run(() => ctl.openEdit(collection))}
              />
            ) : null}
            {capabilities.canDelete ? (
              <MenuItem
                danger
                icon={<Trash2 aria-hidden="true" />}
                label={tc("deleteAriaLabel")}
                disabled={
                  deleteMutation.isPending && deleteMutation.variables === id
                }
                onClick={run(() => ctl.setPendingDelete(collection))}
              />
            ) : null}
          </div>
        );
      }}
    </Popover>
  );
}
