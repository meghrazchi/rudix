import type { ComponentType, ReactNode } from "react";
import { Search } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import {
  buildConnectorRootChips,
  type ScopeCollection,
  type ScopeConnectorConnection,
  type ScopeDocument,
  type ScopeLabels,
  type ScopeListPaging,
} from "@/components/chat/scope-selector-model";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";

/** One way to choose sources, at the start side of the scope menu. */
export function ScopeModeButton({
  label,
  icon: Icon,
  active,
  disabled = false,
  onSelect,
}: {
  label: string;
  icon: ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
  active: boolean;
  disabled?: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      disabled={disabled}
      onClick={onSelect}
      className={clsx(
        "app-focus flex items-center gap-2 rounded-lg px-2.5 py-2 text-start text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50 sm:w-full",
        active && !disabled
          ? "bg-app-accent-soft text-app-accent font-medium"
          : "text-app-ink-muted enabled:hover:bg-app-subtle enabled:hover:text-app-ink",
      )}
    >
      <Icon aria-hidden={true} className="h-4 w-4 shrink-0" />
      <span className="first-letter:uppercase">{label}</span>
    </button>
  );
}

function ScopeSearch({
  value,
  placeholder,
  onChange,
}: {
  value: string;
  placeholder: string;
  onChange: (value: string) => void;
}) {
  return (
    <div className="relative mb-2">
      <Search
        aria-hidden="true"
        className="text-app-ink-subtle absolute start-2.5 top-1/2 h-4 w-4 -translate-y-1/2"
      />
      <input
        type="text"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        aria-label={placeholder}
        className="app-focus border-app-border-control bg-app-surface text-app-ink placeholder:text-app-ink-subtle h-9 w-full rounded-lg border ps-8 pe-3 text-sm"
      />
    </div>
  );
}

function ScopeNote({ children }: { children: ReactNode }) {
  return <p className="text-app-ink-muted p-2 text-sm">{children}</p>;
}

function ScopeCheckbox({
  checked,
  onChange,
  title,
  caption,
}: {
  checked: boolean;
  onChange: () => void;
  title: string;
  caption?: ReactNode;
}) {
  return (
    <label className="hover:bg-app-subtle flex cursor-pointer items-start gap-3 rounded-lg p-2">
      <input
        type="checkbox"
        checked={checked}
        onChange={onChange}
        className="app-focus accent-app-accent mt-0.5 h-4 w-4 shrink-0"
      />
      <span className="min-w-0 flex-1">
        <span className="text-app-ink block truncate text-sm">{title}</span>
        {caption ? (
          <span className="text-app-ink-muted block truncate text-xs">
            {caption}
          </span>
        ) : null}
      </span>
    </label>
  );
}

function ScopePaging({
  paging,
  shown,
}: {
  paging: ScopeListPaging | undefined;
  shown: number;
}) {
  if (!paging) return null;
  return (
    <LoadMoreFooter
      shown={shown}
      total={paging.total}
      hasMore={paging.hasMore}
      isLoadingMore={paging.isLoadingMore}
      onLoadMore={paging.onLoadMore}
      searchHint
    />
  );
}

type PanelProps = {
  labels: ScopeLabels;
  search: string;
  onSearch: (value: string) => void;
  isLoading: boolean;
};

export function ScopeDocumentPanel({
  labels,
  search,
  onSearch,
  isLoading,
  documents,
  loadedCount,
  selectedIds,
  onToggle,
  getSubtitle,
  paging,
}: PanelProps & {
  documents: ScopeDocument[];
  loadedCount: number;
  selectedIds: string[];
  onToggle: (documentId: string) => void;
  getSubtitle?: (document: ScopeDocument) => string;
  paging?: ScopeListPaging;
}) {
  const t = useTranslations("chat.composer");
  return (
    <>
      <ScopeSearch
        value={search}
        placeholder={labels.documentSearchPlaceholder}
        onChange={onSearch}
      />
      {isLoading ? (
        <ScopeNote>{labels.loadingDocuments}</ScopeNote>
      ) : documents.length === 0 ? (
        <ScopeNote>
          {loadedCount === 0
            ? labels.noDocumentsAvailable
            : labels.noDocumentsMatch}
        </ScopeNote>
      ) : (
        documents.map((document) => {
          const selected = selectedIds.includes(document.document_id);
          return (
            <button
              key={document.document_id}
              type="button"
              onClick={() => onToggle(document.document_id)}
              className="app-focus hover:bg-app-subtle flex w-full items-start justify-between gap-3 rounded-lg p-2 text-start"
            >
              <span className="min-w-0">
                <span className="text-app-ink block truncate text-sm">
                  {document.filename}
                </span>
                <span className="text-app-ink-muted block text-xs">
                  {getSubtitle
                    ? getSubtitle(document)
                    : t("documentParts", { count: document.chunk_count })}
                </span>
              </span>
              <span
                className={clsx(
                  "shrink-0 text-xs font-medium",
                  selected ? "text-app-accent" : "text-app-ink-subtle",
                )}
              >
                {selected ? labels.documentSelected : labels.documentSelect}
              </span>
            </button>
          );
        })
      )}
      {isLoading ? null : <ScopePaging paging={paging} shown={loadedCount} />}
    </>
  );
}

export function ScopeCollectionPanel({
  labels,
  search,
  onSearch,
  isLoading,
  collections,
  loadedCount,
  selectedIds,
  onToggle,
  paging,
}: PanelProps & {
  collections: ScopeCollection[];
  loadedCount: number;
  selectedIds: string[];
  onToggle: (collectionId: string) => void;
  paging?: ScopeListPaging;
}) {
  return (
    <>
      <ScopeSearch
        value={search}
        placeholder={labels.selectCollections}
        onChange={onSearch}
      />
      {isLoading ? (
        <ScopeNote>{labels.loadingCollections}</ScopeNote>
      ) : collections.length === 0 ? (
        <ScopeNote>{labels.noCollections}</ScopeNote>
      ) : (
        collections.map((collection) => (
          <ScopeCheckbox
            key={collection.collection_id}
            checked={selectedIds.includes(collection.collection_id)}
            onChange={() => onToggle(collection.collection_id)}
            title={collection.name}
            caption={collection.description}
          />
        ))
      )}
      {isLoading ? null : <ScopePaging paging={paging} shown={loadedCount} />}
    </>
  );
}

export function ScopeConnectorPanel({
  labels,
  search,
  onSearch,
  isLoading,
  connections,
  selectedConnectionIds,
  selectedSourceIds,
  onToggleConnection,
  onToggleSource,
}: PanelProps & {
  connections: ScopeConnectorConnection[];
  selectedConnectionIds: string[];
  selectedSourceIds: string[];
  onToggleConnection: (connectionId: string) => void;
  onToggleSource: (sourceId: string) => void;
}) {
  const t = useTranslations("chat.composer");
  return (
    <>
      <ScopeSearch
        value={search}
        placeholder={labels.selectConnectors}
        onChange={onSearch}
      />
      {isLoading ? (
        <ScopeNote>{labels.loadingConnectors}</ScopeNote>
      ) : connections.length === 0 ? (
        <ScopeNote>{labels.noConnectors}</ScopeNote>
      ) : (
        connections.map((connection) => {
          const selected = selectedConnectionIds.includes(connection.id);
          const roots = buildConnectorRootChips(connection);
          const provider =
            connection.provider_label ??
            connection.provider?.display_name ??
            connection.provider_key ??
            "";
          return (
            <div key={connection.id}>
              <ScopeCheckbox
                checked={selected}
                onChange={() => onToggleConnection(connection.id)}
                title={connection.display_name}
                caption={
                  roots.length > 0
                    ? `${provider} · ${t("sourceCount", { count: roots.length })}`
                    : provider
                }
              />
              {roots.length > 0 ? (
                <div className="flex flex-wrap gap-1.5 ps-9 pb-2">
                  {roots.map((root) => {
                    const rootSelected = selectedSourceIds.includes(root.label);
                    return (
                      <button
                        key={root.id}
                        type="button"
                        aria-pressed={rootSelected}
                        onClick={() => {
                          if (!selected) onToggleConnection(connection.id);
                          onToggleSource(root.label);
                        }}
                        className={clsx(
                          "app-focus rounded-md border px-2 py-1 text-xs transition-colors",
                          rootSelected
                            ? "border-app-accent bg-app-accent-soft text-app-accent"
                            : "border-app-border text-app-ink-muted hover:bg-app-subtle",
                        )}
                      >
                        {root.label}
                      </button>
                    );
                  })}
                </div>
              ) : null}
            </div>
          );
        })
      )}
    </>
  );
}
