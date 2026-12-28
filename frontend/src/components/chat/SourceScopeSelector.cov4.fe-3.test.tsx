import { useLayoutEffect, type ComponentProps } from "react";

import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SourceScopeSelector } from "@/components/chat/SourceScopeSelector";

type SelectorProps = ComponentProps<typeof SourceScopeSelector>;

const props: SelectorProps = {
  triggerLabel: "Current scope",
  labels: {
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
  },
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
};

/** Runs while the selector is being removed, before its listeners are. */
function ResizeOnUnmount() {
  useLayoutEffect(
    () => () => {
      window.dispatchEvent(new Event("resize"));
    },
    [],
  );
  return null;
}

function Harness({ show }: { show: boolean }) {
  return show ? (
    <div>
      <SourceScopeSelector {...props} />
      <ResizeOnUnmount />
    </div>
  ) : null;
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("SourceScopeSelector repositioning", () => {
  it("ignores a resize that arrives after the trigger has gone", () => {
    const view = render(<Harness show />);
    const measure = vi.spyOn(Element.prototype, "getBoundingClientRect");
    fireEvent.click(screen.getByText("Current scope").closest("button")!);
    fireEvent(window, new Event("resize"));
    expect(measure).toHaveBeenCalledTimes(2);

    view.rerender(<Harness show={false} />);

    expect(measure).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it.each([
    [700, 740, { bottom: "76px" }],
    [100, 140, { top: "148px" }],
  ])("opens towards the larger space (trigger at %i)", (top, bottom, place) => {
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({
      top,
      bottom,
      left: 20,
    } as DOMRect);
    render(<SourceScopeSelector {...props} />);
    fireEvent.click(screen.getByText("Current scope").closest("button")!);
    expect(screen.getByRole("menu")).toHaveStyle(place);
  });
});
