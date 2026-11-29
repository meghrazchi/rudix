import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { CollectionDrawerDocuments } from "@/components/collections/CollectionDrawerDocuments";
import type { CollectionDrawerController } from "@/components/collections/useCollectionDetailDrawer";
import type { CollectionCapabilities } from "@/components/collections/collection-format";
import type { CollectionDetailResponse } from "@/lib/api/collections";

// A paused (offline) documents query: neither loading nor failed, with no data.
const controller = {
  tc: (key: string) => key,
  loadMoreDocs: vi.fn(),
  isLoadingMoreDocs: false,
  actionFeedback: null,
  setIsDocumentPickerOpen: vi.fn(),
  setDocumentSaveError: vi.fn(),
  docsQuery: { isLoading: false, isError: false },
  removeDocMutation: { isPending: false, mutate: vi.fn() },
  docs: undefined,
  canLoadMore: false,
  fileIcon: () => "draft",
} as unknown as CollectionDrawerController;

describe("CollectionDrawerDocuments before any documents arrive", () => {
  it("reports a dynamic collection as empty and lists nothing", () => {
    render(
      <CollectionDrawerDocuments
        ctl={controller}
        detail={{ is_dynamic: true } as CollectionDetailResponse}
        capabilities={{ canManageDocuments: true } as CollectionCapabilities}
      />,
    );

    expect(
      screen.getByText(/This dynamic collection has no matching documents yet/),
    ).toBeInTheDocument();
    expect(screen.queryByText("noDocumentsTitle")).toBeNull();
    expect(screen.queryByText("manageDocumentsButton")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
  });
});
