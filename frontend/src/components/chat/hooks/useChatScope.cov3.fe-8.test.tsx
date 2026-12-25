import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ChatScopeMode } from "@/components/chat/chat-types";
import { useChatScope } from "@/components/chat/hooks/useChatScope";

const sources = vi.hoisted(() => ({
  value: {} as Record<string, unknown>,
}));

vi.mock("@/components/chat/hooks/useChatSourceQueries", () => ({
  useChatSourceQueries: () => sources.value,
}));

function setSources(
  overrides: {
    indexed?: string[];
    collectionDocs?: string[] | null;
    collectionLoading?: boolean;
    total?: number;
    connectorDocs?: number;
  } = {},
) {
  const indexed = overrides.indexed ?? ["d1", "d2"];
  sources.value = {
    indexedDocumentIdSet: new Set(indexed),
    collectionDocumentIdSet: overrides.collectionDocs
      ? new Set(overrides.collectionDocs)
      : null,
    selectedCollectionDocsQuery: {
      isLoading: overrides.collectionLoading ?? false,
    },
    totalIndexedDocuments: overrides.total ?? indexed.length,
    connectorDocumentCount: overrides.connectorDocs ?? 0,
  };
}

type Props = {
  documentId: string | null;
  collectionId: string | null;
  connectorId: string | null;
  orgId: string | null;
};

const noQuery: Props = {
  documentId: null,
  collectionId: null,
  connectorId: null,
  orgId: "org-1",
};

function renderScope(initial: Partial<Props> = {}) {
  return renderHook(
    (props: Props) =>
      useChatScope({
        persistedSettings: null,
        documentIdFromQuery: props.documentId,
        collectionIdFromQuery: props.collectionId,
        connectorIdFromQuery: props.connectorId,
        activeOrgId: props.orgId,
      }),
    { initialProps: { ...noQuery, ...initial } },
  );
}

beforeEach(() => {
  setSources();
});

describe("useChatScope organisation changes", () => {
  it("adopts the first organisation and clears the scope when it changes", () => {
    const view = renderScope({ orgId: null });
    act(() => view.result.current.toggleConnectorConnection("conn-1"));
    act(() => view.result.current.toggleProviderSource("root-1"));

    // The organisation arriving for the first time is not a switch.
    view.rerender({ ...noQuery, orgId: "org-1" });
    expect(view.result.current.scopeMode).toBe("connectors");
    expect(view.result.current.selectedConnectorConnectionIds).toEqual([
      "conn-1",
    ]);

    view.rerender({ ...noQuery, orgId: "org-2" });
    expect(view.result.current.scopeMode).toBe("all");
    expect(view.result.current.selectedConnectorConnectionIds).toEqual([]);
    expect(view.result.current.selectedProviderSourceIds).toEqual([]);
    expect(view.result.current.selectedDocumentIds).toEqual([]);
    expect(view.result.current.selectedCollectionIds).toEqual([]);
  });
});

describe("useChatScope query parameters", () => {
  it("ignores a document id that is not indexed", () => {
    const view = renderScope({ documentId: "unknown" });
    expect(view.result.current.scopeMode).toBe("all");
    expect(view.result.current.selectedDocumentIds).toEqual([]);
    expect(view.result.current.effectiveDocumentIds).toEqual([]);
  });

  it("applies a collection id once and lets a document id take priority", () => {
    const view = renderScope({ collectionId: "col-1" });
    expect(view.result.current.scopeMode).toBe("collection");
    expect(view.result.current.selectedCollectionIds).toEqual(["col-1"]);

    act(() => view.result.current.applyScopeMode("all"));
    view.rerender({ ...noQuery, collectionId: "col-1", documentId: "nope" });
    expect(view.result.current.scopeMode).toBe("all");

    // The same collection id is not applied a second time.
    view.rerender({ ...noQuery, collectionId: "col-1" });
    expect(view.result.current.scopeMode).toBe("all");
    expect(view.result.current.selectedCollectionIds).toEqual([]);
  });

  it("applies a connector id once and yields to a collection id", () => {
    const view = renderScope({ connectorId: "conn-9" });
    expect(view.result.current.scopeMode).toBe("connectors");
    expect(view.result.current.selectedConnectorConnectionIds).toEqual([
      "conn-9",
    ]);

    act(() => view.result.current.applyScopeMode("all"));
    view.rerender({ ...noQuery, connectorId: "conn-9", collectionId: "col-2" });
    expect(view.result.current.scopeMode).toBe("collection");

    act(() => view.result.current.applyScopeMode("all"));
    view.rerender({ ...noQuery, connectorId: "conn-9" });
    expect(view.result.current.scopeMode).toBe("all");
    expect(view.result.current.selectedConnectorConnectionIds).toEqual([]);
  });

  it("returns to every source when the address drops the connector", () => {
    const view = renderScope({ connectorId: "conn-9" });
    view.rerender(noQuery);
    expect(view.result.current.scopeMode).toBe("all");
    expect(view.result.current.selectedConnectorConnectionIds).toEqual([]);
  });

  it("keeps a scope that was picked by hand after the connector link", () => {
    const view = renderScope({ connectorId: "conn-9" });
    act(() => view.result.current.applyScopeMode("none"));
    view.rerender(noQuery);
    expect(view.result.current.scopeMode).toBe("none");
  });
});

describe("useChatScope derived values", () => {
  it("sends no documents and no source scope when retrieval is off", () => {
    const view = renderScope();
    act(() => view.result.current.applyScopeMode("none"));
    expect(view.result.current.effectiveDocumentIds).toEqual([]);
    expect(view.result.current.requiresUploadedDocuments).toBe(false);
    expect(view.result.current.buildScopeLabel()).toBe("No retrieval");
    expect(view.result.current.buildSourceScopePayload()).toBeNull();
  });

  it("labels all-document scope with the total or the picked count", () => {
    setSources({ total: 2, connectorDocs: 3 });
    const view = renderScope();
    expect(view.result.current.buildScopeLabel()).toBe("all documents (5)");
    expect(view.result.current.contextScopeItemCount).toBe(5);

    act(() => view.result.current.toggleDocument("d1"));
    expect(view.result.current.buildScopeLabel()).toBe(
      "all documents · 1 selected",
    );
    expect(view.result.current.contextScopeItemCount).toBe(1);
    expect(view.result.current.buildSourceScopePayload()).toBeNull();

    act(() => view.result.current.toggleDocument("d1"));
    expect(view.result.current.selectedDocumentIds).toEqual([]);
  });

  it("labels document scope and keeps the selection only in documents mode", () => {
    const view = renderScope();
    act(() => view.result.current.applyScopeMode("documents"));
    expect(view.result.current.buildScopeLabel()).toBe("all documents (2)");
    act(() => view.result.current.toggleDocument("d2"));
    expect(view.result.current.buildScopeLabel()).toBe(
      "1 document(s) selected",
    );
    expect(view.result.current.effectiveDocumentIds).toEqual(["d2"]);
    act(() => view.result.current.applyScopeMode("documents"));
    expect(view.result.current.selectedDocumentIds).toEqual(["d2"]);
    act(() => view.result.current.applyScopeMode("all"));
    expect(view.result.current.selectedDocumentIds).toEqual([]);
  });

  it("warns for collection scope until a non-empty collection is chosen", () => {
    const view = renderScope();
    act(() => view.result.current.applyScopeMode("collection"));
    expect(view.result.current.scopeWarning).toBe(
      "Select at least one collection to scope retrieval.",
    );
    expect(view.result.current.isScopeInvalid).toBe(true);
    expect(view.result.current.effectiveDocumentIds).toEqual([]);
    expect(view.result.current.buildSourceScopePayload()).toBeNull();

    setSources({ collectionDocs: [], collectionLoading: true });
    act(() => view.result.current.toggleCollection("col-1"));
    expect(view.result.current.scopeWarning).toBeNull();
    expect(view.result.current.effectiveDocumentIds).toEqual([]);

    setSources({ collectionDocs: [] });
    view.rerender(noQuery);
    expect(view.result.current.scopeWarning).toBe(
      "The selected collections have no indexed documents.",
    );

    setSources({ collectionDocs: ["d1"] });
    view.rerender(noQuery);
    expect(view.result.current.scopeWarning).toBeNull();
    expect(view.result.current.effectiveDocumentIds).toEqual(["d1"]);
    expect(view.result.current.buildScopeLabel()).toBe(
      "1 collection(s) selected",
    );
    expect(view.result.current.contextScopeItemCount).toBe(1);
    expect(view.result.current.buildSourceScopePayload()).toEqual({
      mode: "collections",
      collection_ids: ["col-1"],
    });

    act(() => view.result.current.toggleCollection("col-1"));
    expect(view.result.current.selectedCollectionIds).toEqual([]);
  });

  it("builds connector labels and payload from connections and roots", () => {
    const view = renderScope();
    act(() => view.result.current.applyScopeMode("connectors"));
    expect(view.result.current.scopeWarning).toBe(
      "Select at least one connector source to use connector scope.",
    );
    expect(view.result.current.effectiveDocumentIds).toEqual([]);
    expect(view.result.current.buildScopeLabel()).toBe("Connector scope");
    expect(view.result.current.buildSourceScopePayload()).toBeNull();

    act(() => view.result.current.toggleConnectorConnection("conn-1"));
    act(() => view.result.current.toggleProviderSource("root-1"));
    act(() => view.result.current.toggleProviderSource("root-2"));
    expect(view.result.current.scopeWarning).toBeNull();
    expect(view.result.current.contextScopeItemCount).toBe(3);
    expect(view.result.current.buildScopeLabel()).toBe(
      "1 connection · 2 source roots",
    );
    expect(view.result.current.buildSourceScopePayload()).toEqual({
      mode: "connector_sources",
      connection_ids: ["conn-1"],
      provider_source_ids: ["root-1", "root-2"],
    });

    act(() => view.result.current.toggleConnectorConnection("conn-1"));
    act(() => view.result.current.toggleProviderSource("root-1"));
    expect(view.result.current.selectedConnectorConnectionIds).toEqual([]);
    expect(view.result.current.buildScopeLabel()).toBe("1 source root");
  });

  it("treats an unrecognised stored mode as the whole library", () => {
    const view = renderScope();
    act(() =>
      view.result.current.applyScopeMode("legacy" as unknown as ChatScopeMode),
    );
    expect(view.result.current.effectiveDocumentIds).toEqual([]);
    expect(view.result.current.buildScopeLabel()).toBe("all documents (2)");
  });
});
