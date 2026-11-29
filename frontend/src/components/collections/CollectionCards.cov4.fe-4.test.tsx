import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { CollectionCard } from "@/components/collections/CollectionCards";
import type { CollectionListItemResponse } from "@/lib/api/collections";
import { renderWithProviders } from "@/test/render";

function renderCard(isDynamic: boolean) {
  renderWithProviders(
    <CollectionCard
      collection={
        {
          collection_id: "col-1",
          name: "Policies",
          description: null,
          access_policy: "org_wide",
          document_count: 0,
          indexed_count: 0,
          is_dynamic: isDynamic,
          updated_at: "2026-06-01T00:00:00Z",
        } as unknown as CollectionListItemResponse
      }
      isSelected={false}
      capabilities={{
        canCreate: false,
        canEdit: false,
        canDelete: false,
        canManageDocuments: false,
        canManagePolicy: false,
      }}
      onSelect={vi.fn()}
      onEdit={vi.fn()}
      onDelete={vi.fn()}
      isDeleting={false}
    />,
  );
}

describe("CollectionCard dynamic badge", () => {
  it("marks a rule-based collection", () => {
    renderCard(true);

    expect(screen.getByText("Dynamic")).toBeInTheDocument();
  });

  it("leaves a manual collection unmarked", () => {
    renderCard(false);

    expect(screen.queryByText("Dynamic")).not.toBeInTheDocument();
  });
});
