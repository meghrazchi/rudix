"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import {
  ChevronDown,
  CircleOff,
  Files,
  FileText,
  Folder,
  Plug,
  SlidersHorizontal,
} from "lucide-react";
import clsx from "clsx";

import {
  ScopeCollectionPanel,
  ScopeConnectorPanel,
  ScopeDocumentPanel,
  ScopeModeButton,
} from "@/components/chat/ScopeMenuPanels";
import {
  buildConnectorRootChips,
  type ScopeCollection,
  type ScopeConnectorConnection,
  type ScopeDocument,
  type ScopeLabels,
  type ScopeListPaging,
  type SourceScopeMode,
} from "@/components/chat/scope-selector-model";
import { Button } from "@/components/ui/Button";

export type { ScopeListPaging, SourceScopeMode };

type SourceScopeSelectorProps = {
  triggerLabel: string;
  labels: ScopeLabels;
  scopeMode: SourceScopeMode;
  onScopeModeChange: (value: SourceScopeMode) => void;
  selectedCollectionIds: string[];
  selectedConnectorConnectionIds: string[];
  selectedProviderSourceIds: string[];
  selectedDocumentIds: string[];
  collections: ScopeCollection[];
  connectorConnections: ScopeConnectorConnection[];
  indexedDocuments: ScopeDocument[];
  isCollectionsLoading: boolean;
  isConnectorsLoading: boolean;
  isDocumentsLoading: boolean;
  onToggleCollection: (collectionId: string) => void;
  onToggleConnectorConnection: (connectionId: string) => void;
  onToggleProviderSource: (providerSourceId: string) => void;
  onToggleDocument: (documentId: string) => void;
  onDocumentSearchQueryChange?: (value: string) => void;
  /** Sends the collection search to the server (`search`). */
  onCollectionSearchQueryChange?: (value: string) => void;
  documentsPaging?: ScopeListPaging;
  collectionsPaging?: ScopeListPaging;
  getDocumentSubtitle?: (document: ScopeDocument) => string;
};

type ScopeSubmenu = "collections" | "connectors" | "documents";

const SUBMENU_BY_MODE: Record<SourceScopeMode, ScopeSubmenu | null> = {
  all: null,
  none: null,
  collection: "collections",
  connectors: "connectors",
  documents: "documents",
};

export function SourceScopeSelector({
  triggerLabel,
  labels,
  scopeMode,
  onScopeModeChange,
  selectedCollectionIds,
  selectedConnectorConnectionIds,
  selectedProviderSourceIds,
  selectedDocumentIds,
  collections,
  connectorConnections,
  indexedDocuments,
  isCollectionsLoading,
  isConnectorsLoading,
  isDocumentsLoading,
  onToggleCollection,
  onToggleConnectorConnection,
  onToggleProviderSource,
  onToggleDocument,
  onDocumentSearchQueryChange,
  onCollectionSearchQueryChange,
  documentsPaging,
  collectionsPaging,
  getDocumentSubtitle,
}: SourceScopeSelectorProps) {
  const menuRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const [isOpen, setIsOpen] = useState(false);
  const [draftScopeMode, setDraftScopeMode] =
    useState<SourceScopeMode>(scopeMode);
  const [activeScopeSubmenu, setActiveScopeSubmenu] =
    useState<ScopeSubmenu | null>(null);
  const [documentSearchQuery, setDocumentSearchQuery] = useState("");
  const [collectionSearchQuery, setCollectionSearchQuery] = useState("");
  const [connectorSearchQuery, setConnectorSearchQuery] = useState("");
  const [menuStyle, setMenuStyle] = useState<CSSProperties | undefined>(
    undefined,
  );

  const filteredDocuments = useMemo(() => {
    const query = documentSearchQuery.trim().toLowerCase();
    if (!query) return indexedDocuments;
    return indexedDocuments.filter((document) =>
      document.filename.toLowerCase().includes(query),
    );
  }, [documentSearchQuery, indexedDocuments]);

  const filteredCollections = useMemo(() => {
    const query = collectionSearchQuery.trim().toLowerCase();
    if (!query) return collections;
    return collections.filter((collection) =>
      collection.name.toLowerCase().includes(query),
    );
  }, [collectionSearchQuery, collections]);

  const filteredConnectors = useMemo(() => {
    const query = connectorSearchQuery.trim().toLowerCase();
    if (!query) return connectorConnections;
    return connectorConnections.filter((connection) => {
      const rootLabels = buildConnectorRootChips(connection).map(
        (root) => root.label,
      );
      const providerLabel =
        connection.provider_label ?? connection.provider?.display_name ?? "";
      return (
        connection.display_name.toLowerCase().includes(query) ||
        (connection.provider_key?.toLowerCase().includes(query) ?? false) ||
        providerLabel.toLowerCase().includes(query) ||
        rootLabels.some((label) => label.toLowerCase().includes(query))
      );
    });
  }, [connectorConnections, connectorSearchQuery]);

  const closeMenu = useCallback(() => {
    setIsOpen(false);
    setActiveScopeSubmenu(null);
    setDocumentSearchQuery("");
    setCollectionSearchQuery("");
    onCollectionSearchQueryChange?.("");
    setConnectorSearchQuery("");
  }, [onCollectionSearchQueryChange]);

  const updateMenuStyle = useCallback(() => {
    const triggerRect = triggerRef.current?.getBoundingClientRect();
    if (!triggerRect) return;

    const viewportWidth = window.innerWidth;
    const viewportHeight = window.innerHeight;
    const viewportPadding = 12;
    const preferredWidth = Math.min(
      40 * 16,
      viewportWidth - viewportPadding * 2,
    );
    const minLeft = viewportPadding;
    const maxLeft = Math.max(
      viewportPadding,
      viewportWidth - preferredWidth - viewportPadding,
    );
    const preferredLeft = Math.min(
      Math.max(triggerRect.left, minLeft),
      maxLeft,
    );
    const spaceAbove = triggerRect.top - viewportPadding * 2;
    const spaceBelow =
      viewportHeight - triggerRect.bottom - viewportPadding * 2;
    // Above the composer of an open chat, below the one of a new chat.
    const opensBelow = spaceBelow > spaceAbove;
    setMenuStyle({
      position: "fixed",
      left: preferredLeft,
      width: preferredWidth,
      maxHeight: Math.max(280, opensBelow ? spaceBelow : spaceAbove),
      ...(opensBelow
        ? { top: triggerRect.bottom + 8 }
        : { bottom: viewportHeight - triggerRect.top + 8 }),
    });
  }, []);

  useEffect(() => {
    if (!isOpen) return;

    const onPointerDown = (event: PointerEvent) => {
      if (
        menuRef.current &&
        event.target instanceof Node &&
        menuRef.current.contains(event.target)
      ) {
        return;
      }
      closeMenu();
    };

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        closeMenu();
      }
    };

    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [closeMenu, isOpen]);

  useEffect(() => {
    if (!isOpen) return;

    window.addEventListener("resize", updateMenuStyle);
    window.addEventListener("scroll", updateMenuStyle, true);
    return () => {
      window.removeEventListener("resize", updateMenuStyle);
      window.removeEventListener("scroll", updateMenuStyle, true);
    };
  }, [isOpen, updateMenuStyle]);

  const isApplyDisabled =
    (activeScopeSubmenu === "documents" && selectedDocumentIds.length === 0) ||
    (activeScopeSubmenu === "connectors" &&
      selectedConnectorConnectionIds.length === 0 &&
      selectedProviderSourceIds.length === 0) ||
    (activeScopeSubmenu === "collections" &&
      selectedCollectionIds.length === 0);

  function toggleMenu() {
    if (isOpen) {
      setIsOpen(false);
      setMenuStyle(undefined);
      return;
    }
    updateMenuStyle();
    setIsOpen(true);
    setDraftScopeMode(scopeMode);
    setActiveScopeSubmenu(SUBMENU_BY_MODE[scopeMode]);
  }

  function draft(mode: SourceScopeMode) {
    setDraftScopeMode(mode);
    setActiveScopeSubmenu(SUBMENU_BY_MODE[mode]);
  }

  return (
    <div ref={menuRef} className="relative min-w-0">
      <button
        ref={triggerRef}
        type="button"
        onClick={toggleMenu}
        aria-expanded={isOpen}
        aria-haspopup="menu"
        className={clsx(
          "app-focus hover:bg-app-muted hover:text-app-ink inline-flex h-9 max-w-full items-center gap-1.5 rounded-lg px-2.5 text-sm font-medium transition-colors",
          isOpen ? "bg-app-muted text-app-ink" : "text-app-ink-muted",
        )}
      >
        <SlidersHorizontal aria-hidden="true" className="h-4 w-4 shrink-0" />
        <span className="truncate first-letter:uppercase">{triggerLabel}</span>
        <span className="sr-only">
          <span>{labels.triggerAriaLabel}</span>{" "}
          <span>{labels.allDocumentsHint}</span>
        </span>
        <ChevronDown
          aria-hidden="true"
          className={clsx(
            "h-4 w-4 shrink-0 transition-transform",
            isOpen && "rotate-180",
          )}
        />
      </button>

      {isOpen && (
        <div
          role="menu"
          aria-label={labels.triggerAriaLabel}
          style={menuStyle}
          className="border-app-border bg-app-surface z-50 flex flex-col overflow-hidden rounded-xl border shadow-lg"
        >
          <div className="flex min-h-0 flex-1 flex-col sm:min-h-72 sm:flex-row">
            <div className="border-app-border flex shrink-0 flex-wrap gap-1 border-b p-2 sm:w-48 sm:flex-col sm:flex-nowrap sm:border-e sm:border-b-0">
              <ScopeModeButton
                label={labels.scopeAllDocuments}
                icon={Files}
                active={draftScopeMode === "all"}
                onSelect={() => draft("all")}
              />
              <ScopeModeButton
                label={labels.selectDocuments}
                icon={FileText}
                active={draftScopeMode === "documents"}
                onSelect={() => draft("documents")}
              />
              <ScopeModeButton
                label={labels.scopeCollection}
                icon={Folder}
                active={draftScopeMode === "collection"}
                disabled={collections.length === 0}
                onSelect={() => draft("collection")}
              />
              <ScopeModeButton
                label={labels.scopeConnectors}
                icon={Plug}
                active={draftScopeMode === "connectors"}
                disabled={connectorConnections.length === 0}
                onSelect={() => draft("connectors")}
              />
              {labels.scopeNoRag ? (
                <ScopeModeButton
                  label={labels.scopeNoRag}
                  icon={CircleOff}
                  active={draftScopeMode === "none"}
                  onSelect={() => draft("none")}
                />
              ) : null}
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto p-3">
              {activeScopeSubmenu === "documents" ? (
                <ScopeDocumentPanel
                  labels={labels}
                  search={documentSearchQuery}
                  onSearch={(value) => {
                    setDocumentSearchQuery(value);
                    onDocumentSearchQueryChange?.(value);
                  }}
                  isLoading={isDocumentsLoading}
                  documents={filteredDocuments}
                  loadedCount={indexedDocuments.length}
                  selectedIds={selectedDocumentIds}
                  onToggle={onToggleDocument}
                  getSubtitle={getDocumentSubtitle}
                  paging={documentsPaging}
                />
              ) : null}
              {activeScopeSubmenu === "collections" ? (
                <ScopeCollectionPanel
                  labels={labels}
                  search={collectionSearchQuery}
                  onSearch={(value) => {
                    setCollectionSearchQuery(value);
                    onCollectionSearchQueryChange?.(value);
                  }}
                  isLoading={isCollectionsLoading}
                  collections={filteredCollections}
                  loadedCount={collections.length}
                  selectedIds={selectedCollectionIds}
                  onToggle={onToggleCollection}
                  paging={collectionsPaging}
                />
              ) : null}
              {activeScopeSubmenu === "connectors" ? (
                <ScopeConnectorPanel
                  labels={labels}
                  search={connectorSearchQuery}
                  onSearch={setConnectorSearchQuery}
                  isLoading={isConnectorsLoading}
                  connections={filteredConnectors}
                  selectedConnectionIds={selectedConnectorConnectionIds}
                  selectedSourceIds={selectedProviderSourceIds}
                  onToggleConnection={onToggleConnectorConnection}
                  onToggleSource={onToggleProviderSource}
                />
              ) : null}
              {activeScopeSubmenu === null ? (
                <p className="text-app-ink-muted p-2 text-sm">
                  {labels.allDocumentsHint}
                </p>
              ) : null}
            </div>
          </div>

          <div className="border-app-border flex shrink-0 items-center justify-end gap-2 border-t p-3">
            <Button variant="ghost" size="sm" onClick={closeMenu}>
              {labels.cancel}
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={isApplyDisabled}
              onClick={() => {
                onScopeModeChange(draftScopeMode);
                closeMenu();
              }}
            >
              {labels.apply}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
