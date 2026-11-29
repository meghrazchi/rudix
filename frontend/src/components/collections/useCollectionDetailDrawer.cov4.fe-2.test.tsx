import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { useCollectionDetailDrawer } from "@/components/collections/useCollectionDetailDrawer";

const api = vi.hoisted(() => ({
  addDocumentToCollection: vi.fn(),
  removeDocumentFromCollection: vi.fn(),
}));

vi.mock("@/lib/api/collections", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/collections")>()),
  getCollection: () => new Promise(() => {}),
  listCollectionDocuments: () => new Promise(() => {}),
  addDocumentToCollection: (...a: unknown[]) =>
    api.addDocumentToCollection(...a),
  removeDocumentFromCollection: (...a: unknown[]) =>
    api.removeDocumentFromCollection(...a),
}));

describe("useCollectionDetailDrawer before membership loads", () => {
  it("only adds the picked documents and removes nothing", async () => {
    api.addDocumentToCollection.mockResolvedValue(undefined);
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useCollectionDetailDrawer("col-1"), {
      wrapper,
    });
    expect(result.current.existingDocumentIds).toEqual([]);

    act(() => {
      result.current.manageDocumentsMutation.mutate(["d-1"]);
    });

    await waitFor(() =>
      expect(api.addDocumentToCollection).toHaveBeenCalledWith("col-1", "d-1"),
    );
    expect(api.removeDocumentFromCollection).not.toHaveBeenCalled();
  });
});
