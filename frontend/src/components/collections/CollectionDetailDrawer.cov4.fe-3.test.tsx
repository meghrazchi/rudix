import { onlineManager } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CollectionDetailDrawer } from "@/components/collections/CollectionDetailDrawer";
import { resolveCollectionCapabilities } from "@/components/collections/collection-format";
import { renderWithProviders } from "@/test/render";

const mockApi = vi.hoisted(() => ({
  getCollection: vi.fn(),
}));

vi.mock("@/lib/api/collections", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/collections")>()),
  getCollection: (...a: unknown[]) => mockApi.getCollection(...a),
}));

afterEach(() => {
  onlineManager.setOnline(true);
});

describe("CollectionDetailDrawer while offline", () => {
  it("shows only the frame until the collection can be fetched", () => {
    onlineManager.setOnline(false);
    renderWithProviders(
      <CollectionDetailDrawer
        collectionId="col-1"
        capabilities={resolveCollectionCapabilities("member")}
        onClose={vi.fn()}
        onEdit={vi.fn()}
      />,
    );

    expect(
      screen.getByRole("heading", { name: "Collection Details" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Edit" }),
    ).not.toBeInTheDocument();
    expect(mockApi.getCollection).not.toHaveBeenCalled();
  });
});
