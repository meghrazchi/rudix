import type { ComponentProps } from "react";

import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SourceScopeSelector } from "@/components/chat/SourceScopeSelector";

type SelectorProps = ComponentProps<typeof SourceScopeSelector>;

const labels: SelectorProps["labels"] = {
  triggerAriaLabel: "Select scope",
  scopeAllDocuments: "All documents",
  scopeCollection: "Collections",
  scopeConnectors: "Connectors",
  scopeNoRag: "Without retrieval",
  selectDocuments: "Select documents",
  documentSearchPlaceholder: "Search documents",
  selectCollections: "Search collections",
  selectConnectors: "Search connectors",
  loadingDocuments: "Loading documents",
  loadingCollections: "Loading collections",
  loadingConnectors: "Loading connectors",
  noDocumentsAvailable: "Nothing indexed",
  noDocumentsMatch: "No match",
  noCollections: "No collections",
  noConnectors: "No connectors",
  documentSelected: "Chosen",
  documentSelect: "Choose",
  allDocumentsHint: "Every file",
  cancel: "Cancel",
  apply: "Apply",
};

const connections: SelectorProps["connectorConnections"] = [
  {
    id: "wiki",
    display_name: "Team wiki",
    provider_key: "confluence",
    auth_config: { space_keys: ["ENG", " ", "HR"] },
    provider: { display_name: "Atlassian" },
  },
  {
    id: "drive",
    display_name: "Shared drive",
    provider_key: "google_drive",
    auth_config: { folder_ids: ["folder-a"], drive_ids: "not-a-list" },
    provider_label: "Google Drive",
  },
  {
    id: "drive2",
    display_name: "Second drive",
    provider_key: "google_drive",
    auth_config: { drive_ids: ["drive-z"] },
  },
  {
    id: "broken",
    display_name: "Broken wiki",
    provider_key: "confluence",
    auth_config: { space_keys: "ENG" },
  },
  { id: "other", display_name: "Ticketing", provider_key: "jira" },
  { id: "bare", display_name: "Manual feed" },
  {
    id: "custom",
    display_name: "Custom source",
    rootChips: [{ id: "custom:x", label: "Handbook" }],
  },
];

function renderSelector(overrides: Partial<SelectorProps> = {}) {
  const props: SelectorProps = {
    headingLabel: "Scope",
    triggerLabel: "Current scope",
    labels,
    scopeMode: "all",
    onScopeModeChange: vi.fn(),
    selectedCollectionIds: [],
    selectedConnectorConnectionIds: [],
    selectedProviderSourceIds: [],
    selectedDocumentIds: [],
    collections: [],
    connectorConnections: [],
    indexedDocuments: [],
    isCollectionsLoading: false,
    isConnectorsLoading: false,
    isDocumentsLoading: false,
    onToggleCollection: vi.fn(),
    onToggleConnectorConnection: vi.fn(),
    onToggleProviderSource: vi.fn(),
    onToggleDocument: vi.fn(),
    ...overrides,
  };
  render(<SourceScopeSelector {...props} />);
  return props;
}

function trigger() {
  return screen.getByRole("button", { name: /Select scope/ });
}

function open() {
  fireEvent.click(trigger());
}

function apply() {
  return screen.getByRole("button", { name: "Apply" });
}

const originalWidth = window.innerWidth;

afterEach(() => {
  window.innerWidth = originalWidth;
});

describe("SourceScopeSelector menu lifecycle", () => {
  it("toggles from the trigger", () => {
    renderSelector();

    open();
    expect(screen.getByRole("menu")).toBeInTheDocument();
    expect(trigger()).toHaveAttribute("aria-expanded", "true");
    open();
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("closes on Escape, outside pointer and Cancel but not inside clicks", () => {
    const onCollectionSearchQueryChange = vi.fn();
    renderSelector({ onCollectionSearchQueryChange });

    open();
    fireEvent.pointerDown(screen.getByRole("menu"));
    fireEvent.keyDown(document, { key: "Enter" });
    expect(screen.getByRole("menu")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(onCollectionSearchQueryChange).toHaveBeenLastCalledWith("");

    open();
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    open();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("repositions within the viewport when the window resizes", () => {
    renderSelector();
    open();
    const menu = screen.getByRole("menu");
    expect(menu.style.position).toBe("fixed");

    window.innerWidth = 400;
    act(() => {
      window.dispatchEvent(new Event("resize"));
    });

    expect(menu.style.width).toBe("376px");
    expect(menu.style.left).toBe("12px");
  });

  it.each([
    ["all", "Every file"],
    ["none", "Every file"],
  ] as const)("starts %s mode on the hint panel", (scopeMode, hint) => {
    renderSelector({ scopeMode });
    open();

    expect(screen.getAllByText(hint)).toHaveLength(2);
    expect(apply()).toBeEnabled();
  });

  it("applies the drafted mode", () => {
    const props = renderSelector();
    open();

    fireEvent.click(screen.getByRole("button", { name: /Without retrieval/ }));
    fireEvent.click(apply());

    expect(props.onScopeModeChange).toHaveBeenCalledWith("none");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    open();
    fireEvent.click(screen.getByRole("button", { name: "All documents" }));
    fireEvent.click(apply());
    expect(props.onScopeModeChange).toHaveBeenLastCalledWith("all");
  });

  it("disables empty collection and connector entries", () => {
    renderSelector();
    open();

    expect(screen.getByRole("button", { name: "Collections" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Connectors" })).toBeDisabled();
  });
});

describe("SourceScopeSelector documents", () => {
  const documents = [
    { document_id: "d1", filename: "alpha.pdf", chunk_count: 2 },
    { document_id: "d2", filename: "beta.pdf", chunk_count: 7 },
  ];

  it("shows loading without a paging footer", () => {
    renderSelector({
      scopeMode: "documents",
      isDocumentsLoading: true,
      documentsPaging: {
        total: 3,
        hasMore: true,
        isLoadingMore: false,
        onLoadMore: vi.fn(),
      },
    });
    open();

    expect(screen.getByText("Loading documents")).toBeInTheDocument();
    expect(screen.queryByTestId("load-more-count")).not.toBeInTheDocument();
  });

  it("distinguishes nothing indexed from no match", () => {
    renderSelector({ scopeMode: "documents" });
    open();

    expect(screen.getByText("Nothing indexed")).toBeInTheDocument();
    expect(apply()).toBeDisabled();
  });

  it("filters, toggles and labels selected documents", () => {
    const onDocumentSearchQueryChange = vi.fn();
    const props = renderSelector({
      scopeMode: "documents",
      indexedDocuments: documents,
      selectedDocumentIds: ["d1"],
      onDocumentSearchQueryChange,
    });
    open();

    expect(screen.getByText("2 chunks")).toBeInTheDocument();
    expect(screen.getByText("Chosen")).toBeInTheDocument();
    expect(apply()).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: /beta\.pdf/ }));
    expect(props.onToggleDocument).toHaveBeenCalledWith("d2");

    const search = screen.getByPlaceholderText("Search documents");
    fireEvent.change(search, { target: { value: "BET" } });
    expect(onDocumentSearchQueryChange).toHaveBeenCalledWith("BET");
    expect(screen.queryByText("alpha.pdf")).not.toBeInTheDocument();
    fireEvent.change(search, { target: { value: "zzz" } });
    expect(screen.getByText("No match")).toBeInTheDocument();
  });

  it("uses the supplied subtitle", () => {
    renderSelector({
      scopeMode: "documents",
      indexedDocuments: documents,
      getDocumentSubtitle: (document) => `${document.document_id} subtitle`,
    });
    open();

    expect(screen.getByText("d1 subtitle")).toBeInTheDocument();
  });
});

describe("SourceScopeSelector collections", () => {
  const collections = [
    { collection_id: "c1", name: "Finance", description: "Ledgers" },
    { collection_id: "c2", name: "Legal" },
  ];

  it("shows loading and empty states", () => {
    renderSelector({ scopeMode: "collection", isCollectionsLoading: true });
    open();

    expect(screen.getByText("Loading collections")).toBeInTheDocument();
    expect(apply()).toBeDisabled();
  });

  it("reports when there are no collections", () => {
    renderSelector({ scopeMode: "collection" });
    open();

    expect(screen.getByText("No collections")).toBeInTheDocument();
  });

  it("opens from the side menu, filters and toggles", () => {
    const props = renderSelector({
      collections,
      selectedCollectionIds: ["c2"],
    });
    open();
    fireEvent.click(screen.getByRole("button", { name: "Collections" }));

    expect(screen.getByText("Ledgers")).toBeInTheDocument();
    const [finance, legal] = screen.getAllByRole("checkbox");
    expect(finance).not.toBeChecked();
    expect(legal).toBeChecked();
    fireEvent.click(finance);
    expect(props.onToggleCollection).toHaveBeenCalledWith("c1");

    fireEvent.change(screen.getByPlaceholderText("Search collections"), {
      target: { value: "leg" },
    });
    expect(screen.queryByText("Finance")).not.toBeInTheDocument();
    fireEvent.click(apply());
    expect(props.onScopeModeChange).toHaveBeenCalledWith("collection");
  });
});

describe("SourceScopeSelector connectors", () => {
  it("shows the loading state", () => {
    renderSelector({ scopeMode: "connectors", isConnectorsLoading: true });
    open();

    expect(screen.getByText("Loading connectors")).toBeInTheDocument();
    expect(apply()).toBeDisabled();
  });

  it("reports when there are no connectors", () => {
    renderSelector({ scopeMode: "connectors" });
    open();

    expect(screen.getByText("No connectors")).toBeInTheDocument();
  });

  it("derives source chips and provider captions per provider", () => {
    renderSelector({ connectorConnections: connections });
    open();
    fireEvent.click(screen.getByRole("button", { name: "Connectors" }));

    for (const root of ["ENG", "HR", "folder-a", "drive-z", "Handbook"]) {
      expect(screen.getByRole("button", { name: root })).toBeInTheDocument();
    }
    expect(screen.getByText("Atlassian · 2 sources")).toBeInTheDocument();
    expect(screen.getByText("Google Drive · 1 source")).toBeInTheDocument();
    expect(screen.getByText("google_drive · 1 source")).toBeInTheDocument();
    expect(screen.getByText("confluence")).toBeInTheDocument();
    expect(screen.getByText("jira")).toBeInTheDocument();
  });

  it.each([
    ["team", "Team wiki"],
    ["jira", "Ticketing"],
    ["atlassian", "Team wiki"],
    ["google drive", "Shared drive"],
    ["handbook", "Custom source"],
    ["manual", "Manual feed"],
  ])("finds %s by name, provider or root", (query, expected) => {
    renderSelector({
      scopeMode: "connectors",
      connectorConnections: connections,
    });
    open();

    fireEvent.change(screen.getByPlaceholderText("Search connectors"), {
      target: { value: query },
    });

    expect(screen.getByText(expected)).toBeInTheDocument();
    expect(screen.getAllByRole("checkbox")).toHaveLength(1);
  });

  it("shows the empty state when nothing matches", () => {
    renderSelector({
      scopeMode: "connectors",
      connectorConnections: connections,
    });
    open();

    fireEvent.change(screen.getByPlaceholderText("Search connectors"), {
      target: { value: "zzz" },
    });

    expect(screen.getByText("No connectors")).toBeInTheDocument();
  });

  it("toggles connections and selects the parent with a new root", () => {
    const props = renderSelector({
      scopeMode: "connectors",
      connectorConnections: [connections[0], connections[6]],
      selectedConnectorConnectionIds: ["wiki"],
      selectedProviderSourceIds: ["ENG"],
    });
    open();

    const [wiki, custom] = screen.getAllByRole("checkbox");
    expect(wiki).toBeChecked();
    fireEvent.click(custom);
    expect(props.onToggleConnectorConnection).toHaveBeenCalledWith("custom");

    vi.mocked(props.onToggleConnectorConnection).mockClear();
    fireEvent.click(screen.getByRole("button", { name: "HR" }));
    expect(props.onToggleConnectorConnection).not.toHaveBeenCalled();
    expect(props.onToggleProviderSource).toHaveBeenCalledWith("HR");

    fireEvent.click(screen.getByRole("button", { name: "Handbook" }));
    expect(props.onToggleConnectorConnection).toHaveBeenCalledWith("custom");
    expect(props.onToggleProviderSource).toHaveBeenCalledWith("Handbook");
  });

  it("allows applying when only a source root is selected", () => {
    const props = renderSelector({
      scopeMode: "connectors",
      connectorConnections: connections,
      selectedProviderSourceIds: ["ENG"],
    });
    open();

    fireEvent.click(apply());

    expect(props.onScopeModeChange).toHaveBeenCalledWith("connectors");
  });
});
