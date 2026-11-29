import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ScopeControls } from "@/components/chat/ScopeControls";
import { CONTEXT_MODAL_PAGE_SIZE } from "@/components/chat/chat-types";
import type { ChatScopeController } from "@/components/chat/hooks/useChatScope";
import type { ContextModalController } from "@/components/chat/hooks/useContextModal";

function idleQuery(overrides: Record<string, unknown> = {}) {
  return {
    isLoading: false,
    isError: false,
    isFetching: false,
    error: null,
    data: undefined,
    refetch: vi.fn(),
    ...overrides,
  };
}

function makeScope(overrides: Record<string, unknown> = {}) {
  return {
    collectionsListQuery: idleQuery(),
    collectionsSearch: {
      search: "",
      setSearch: vi.fn(),
      total: 0,
      hasMore: false,
      isLoadingMore: false,
      loadMore: vi.fn(),
    },
    collections: [],
    selectedCollectionIds: [],
    toggleCollection: vi.fn(),
    filteredSelectedDocumentIds: [],
    toggleDocument: vi.fn(),
    scopeMode: "all",
    hasConnectorScopeSelection: false,
    contextScopeItemCount: 4,
    connectorConnectionsQuery: idleQuery(),
    connectorConnections: [],
    selectedConnectorConnectionIds: [],
    selectedProviderSourceIds: [],
    toggleConnectorConnection: vi.fn(),
    toggleProviderSource: vi.fn(),
    ...overrides,
  };
}

function makeModal(overrides: Record<string, unknown> = {}) {
  return {
    contextModalRef: { current: null },
    contextSearchQuery: "",
    setContextSearchQuery: vi.fn(),
    setContextPage: vi.fn(),
    isContextModalOpen: true,
    setIsContextModalOpen: vi.fn(),
    contextModalQuery: idleQuery({ data: { items: [] } }),
    contextModalTotal: 0,
    contextPageCount: 1,
    boundedContextPage: 1,
    contextPageStartIndex: 0,
    contextPageEndIndex: 0,
    ...overrides,
  };
}

function renderControls(
  scopeOverrides: Record<string, unknown> = {},
  modalOverrides: Record<string, unknown> = {},
) {
  const scope = makeScope(scopeOverrides);
  const modal = makeModal(modalOverrides);
  const view = render(
    <ScopeControls
      scope={scope as unknown as ChatScopeController}
      contextModal={modal as unknown as ContextModalController}
    />,
  );
  return { scope, modal, ...view };
}

describe("ScopeControls dialog", () => {
  it("renders nothing while closed", () => {
    const { container } = renderControls({}, { isContextModalOpen: false });

    expect(container).toBeEmptyDOMElement();
  });

  it.each(["Close", "Done"])(
    "resets search and page when %s is pressed",
    (name) => {
      const { modal } = renderControls();

      fireEvent.click(screen.getByRole("button", { name }));

      expect(modal.setIsContextModalOpen).toHaveBeenCalledWith(false);
      expect(modal.setContextSearchQuery).toHaveBeenCalledWith("");
      expect(modal.setContextPage).toHaveBeenCalledWith(1);
    },
  );

  it("returns to page one when the document search changes", () => {
    const { modal } = renderControls();

    fireEvent.change(
      screen.getByPlaceholderText("Search indexed documents..."),
      { target: { value: "leave" } },
    );

    expect(modal.setContextSearchQuery).toHaveBeenCalledWith("leave");
    expect(modal.setContextPage).toHaveBeenCalledWith(1);
  });
});

describe("ScopeControls collections", () => {
  it("shows loading without a count footer", () => {
    renderControls({
      collectionsListQuery: idleQuery({ isLoading: true }),
    });

    expect(screen.getByText("loading collections...")).toBeInTheDocument();
    expect(screen.queryByTestId("load-more-count")).not.toBeInTheDocument();
  });

  it("retries a failed collection list", () => {
    const collectionsListQuery = idleQuery({
      isError: true,
      error: new Error("collections down"),
    });
    renderControls({ collectionsListQuery });

    expect(screen.getByText("collections down")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(collectionsListQuery.refetch).toHaveBeenCalledTimes(1);
  });

  it("shows the empty collection message", () => {
    renderControls();

    expect(screen.getByText("No collections yet")).toBeInTheDocument();
  });

  it("marks selected collections and toggles on click", () => {
    const { scope } = renderControls({
      collections: [
        { collection_id: "c1", name: "Finance", description: null },
        { collection_id: "c2", name: "Legal", description: "Contracts" },
      ],
      selectedCollectionIds: ["c2"],
      scopeMode: "collection",
    });

    expect(
      screen.getByRole("button", {
        name: /Finance.*collection scope.*Select$/,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Legal.*Contracts.*Selected/ }),
    ).toBeInTheDocument();
    expect(screen.getByText("1 collection(s) selected")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Finance/ }));
    expect(scope.toggleCollection).toHaveBeenCalledWith("c1");
  });
});

describe("ScopeControls documents", () => {
  it("shows the document loading state", () => {
    renderControls({}, { contextModalQuery: idleQuery({ isLoading: true }) });

    expect(screen.getByText("Loading documents...")).toBeInTheDocument();
  });

  it("retries a failed document list", () => {
    const contextModalQuery = idleQuery({
      isError: true,
      error: new Error("documents down"),
    });
    renderControls({}, { contextModalQuery });

    expect(screen.getByText("documents down")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(contextModalQuery.refetch).toHaveBeenCalledTimes(1);
  });

  it("links to the documents page when nothing is indexed", () => {
    renderControls();

    expect(
      screen.getByRole("link", { name: "Go to documents upload" }),
    ).toHaveAttribute("href", "/documents");
  });

  it("explains an empty search result", () => {
    renderControls({}, { contextSearchQuery: "zzz" });

    expect(
      screen.getByText("No documents match your search."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Try a different filename or file type."),
    ).toBeInTheDocument();
  });

  it("lists documents with their checked state and toggles them", () => {
    const { scope } = renderControls(
      { filteredSelectedDocumentIds: ["d2"], scopeMode: "documents" },
      {
        contextModalQuery: idleQuery({
          data: {
            items: [
              {
                document_id: "d1",
                filename: "a.pdf",
                chunk_count: 3,
                updated_at: "2026-05-01T00:00:00Z",
              },
              {
                document_id: "d2",
                filename: "b.pdf",
                chunk_count: 5,
                updated_at: "2026-05-01T00:00:00Z",
              },
            ],
          },
        }),
      },
    );

    const [first, second] = screen.getAllByRole("checkbox");
    expect(first).not.toBeChecked();
    expect(second).toBeChecked();
    expect(screen.getByText("1 document(s) selected")).toBeInTheDocument();
    expect(screen.getByText(/3 chunks • updated/)).toBeInTheDocument();
    fireEvent.click(first);
    expect(scope.toggleDocument).toHaveBeenCalledWith("d1");
  });

  it("renders an empty list before any data arrives", () => {
    renderControls({}, { contextModalQuery: idleQuery() });

    expect(screen.queryByRole("listitem")).not.toBeInTheDocument();
    expect(
      screen.getByText("All 4 indexed files included"),
    ).toBeInTheDocument();
  });
});

describe("ScopeControls footer and paging", () => {
  it.each([
    [{ scopeMode: "collection" }, "select collections"],
    [{ scopeMode: "connectors" }, "Select connector sources"],
    [
      { scopeMode: "connectors", hasConnectorScopeSelection: true },
      "4 connector(s) selected",
    ],
  ])("summarizes %o", (overrides, expected) => {
    renderControls(overrides);

    expect(screen.getByText(expected)).toBeInTheDocument();
  });

  it("steps pages within bounds", () => {
    const total = CONTEXT_MODAL_PAGE_SIZE * 3;
    const { modal } = renderControls(
      {},
      {
        contextModalTotal: total,
        contextPageCount: 3,
        boundedContextPage: 2,
        contextPageStartIndex: 1,
        contextPageEndIndex: 2,
      },
    );

    expect(screen.getByText(`Showing 1-2 of ${total}`)).toBeInTheDocument();
    expect(screen.getByText("Page 2 of 3")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    const [previous] = modal.setContextPage.mock.calls[0];
    const [next] = modal.setContextPage.mock.calls[1];
    expect(previous(3)).toBe(2);
    expect(previous(1)).toBe(1);
    expect(next(2)).toBe(3);
    expect(next(3)).toBe(3);
  });

  it.each([
    [1, false, true, false],
    [3, false, false, true],
    [2, true, true, true],
  ])(
    "disables paging on page %s (fetching=%s)",
    (page, isFetching, previousDisabled, nextDisabled) => {
      renderControls(
        {},
        {
          contextModalTotal: CONTEXT_MODAL_PAGE_SIZE * 3,
          contextPageCount: 3,
          boundedContextPage: page,
          contextModalQuery: idleQuery({ data: { items: [] }, isFetching }),
        },
      );

      const previous = screen.getByRole("button", { name: "Previous" });
      const next = screen.getByRole("button", { name: "Next" });
      expect(previous.hasAttribute("disabled")).toBe(previousDisabled);
      expect(next.hasAttribute("disabled")).toBe(nextDisabled);
    },
  );
});

describe("ScopeConnectorSection inside ScopeControls", () => {
  const connections = [
    {
      id: "conn-1",
      display_name: "Team wiki",
      provider_key: "confluence",
      external_account_id: "acme",
      auth_config: { space_keys: ["ENG", "HR"] },
    },
    {
      id: "conn-2",
      display_name: "Portal",
      provider_key: "share_point",
      external_account_id: null,
    },
  ];

  it("shows the connector loading state", () => {
    renderControls({
      connectorConnectionsQuery: idleQuery({ isLoading: true }),
    });

    expect(screen.getByText("Loading connectors...")).toBeInTheDocument();
  });

  it("retries a failed connector list", () => {
    const connectorConnectionsQuery = idleQuery({
      isError: true,
      error: new Error("connectors down"),
    });
    renderControls({ connectorConnectionsQuery });

    expect(screen.getByText("connectors down")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(connectorConnectionsQuery.refetch).toHaveBeenCalledTimes(1);
  });

  it("shows the empty connector message", () => {
    renderControls();

    expect(
      screen.getByText("No connector connections are available yet."),
    ).toBeInTheDocument();
  });

  it("describes providers, roots and selection, and toggles a connection", () => {
    const { scope } = renderControls({
      connectorConnections: connections,
      selectedConnectorConnectionIds: ["conn-1"],
      selectedProviderSourceIds: ["ENG"],
    });

    expect(screen.getByText("Confluence · acme")).toBeInTheDocument();
    expect(screen.getByText("Share Point")).toBeInTheDocument();
    expect(screen.getByText("2 selected")).toBeInTheDocument();
    expect(
      screen.getByText("Use the connection to search all synced items."),
    ).toBeInTheDocument();
    expect(screen.getByText("Selected")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Portal/ }));
    expect(scope.toggleConnectorConnection).toHaveBeenCalledWith("conn-2");

    scope.toggleConnectorConnection.mockClear();
    fireEvent.click(screen.getByRole("button", { name: "HR" }));
    expect(scope.toggleConnectorConnection).not.toHaveBeenCalled();
    expect(scope.toggleProviderSource).toHaveBeenCalledWith("HR");
  });

  it("selects the connection along with its first chosen root", () => {
    const { scope } = renderControls({
      connectorConnections: [connections[0]],
    });

    fireEvent.click(screen.getByRole("button", { name: "ENG" }));

    expect(scope.toggleConnectorConnection).toHaveBeenCalledWith("conn-1");
    expect(scope.toggleProviderSource).toHaveBeenCalledWith("ENG");
  });
});
