import { StrictMode } from "react";

import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useChatScope } from "@/components/chat/hooks/useChatScope";

const sources = vi.hoisted(() => ({
  value: {} as Record<string, unknown>,
}));

vi.mock("@/components/chat/hooks/useChatSourceQueries", () => ({
  useChatSourceQueries: () => sources.value,
}));

/** A fresh object each time, as when the document list is fetched again. */
function setSources() {
  sources.value = {
    indexedDocumentIdSet: new Set(["d1", "d2"]),
    collectionDocumentIdSet: null,
    selectedCollectionDocsQuery: { isLoading: false },
    totalIndexedDocuments: 2,
    connectorDocumentCount: 0,
  };
}

beforeEach(() => {
  setSources();
});

describe("useChatScope repeated effects", () => {
  it("keeps the stored scope when effects run twice for one organisation", () => {
    const view = renderHook(
      () =>
        useChatScope({
          persistedSettings: {
            scopeMode: "connectors",
            selectedConnectorConnectionIds: ["conn-1"],
          } as Parameters<typeof useChatScope>[0]["persistedSettings"],
          documentIdFromQuery: null,
          collectionIdFromQuery: null,
          connectorIdFromQuery: null,
          activeOrgId: "org-1",
        }),
      { wrapper: StrictMode },
    );

    expect(view.result.current.scopeMode).toBe("connectors");
    expect(view.result.current.selectedConnectorConnectionIds).toEqual([
      "conn-1",
    ]);
  });

  it("does not re-apply a linked document when the list refreshes", () => {
    const view = renderHook(() =>
      useChatScope({
        persistedSettings: null,
        documentIdFromQuery: "d1",
        collectionIdFromQuery: null,
        connectorIdFromQuery: null,
        activeOrgId: "org-1",
      }),
    );
    expect(view.result.current.scopeMode).toBe("documents");
    expect(view.result.current.selectedDocumentIds).toEqual(["d1"]);

    act(() => view.result.current.applyScopeMode("all"));
    setSources();
    view.rerender();

    expect(view.result.current.scopeMode).toBe("all");
    expect(view.result.current.selectedDocumentIds).toEqual([]);
  });
});
