"use client";

import { useRef, type KeyboardEvent, type ReactNode } from "react";
import clsx from "clsx";
import { useLocale } from "next-intl";

import { DocumentChunksTab } from "@/components/documents/detail/DocumentChunksTab";
import { DocumentErrorsTab } from "@/components/documents/detail/DocumentErrorsTab";
import { DocumentLifecycleTimeline } from "@/components/documents/detail/DocumentLifecycleTimeline";
import { DocumentOverviewTab } from "@/components/documents/detail/DocumentOverviewTab";
import { DocumentQualityTab } from "@/components/documents/detail/DocumentQualityTab";
import { DocumentRelationsTab } from "@/components/documents/detail/DocumentRelationsTab";
import type { DetailSectionProps } from "@/components/documents/detail/useDocumentDetail";
import { DocumentMetadataPanel } from "@/components/documents/DocumentMetadataPanel";
import { DocumentVersionHistoryPanel } from "@/components/documents/DocumentVersionHistoryPanel";
import { getLocaleDirection } from "@/i18n/direction";
import { nextTabForKey } from "@/lib/tablist-keyboard";

const TABS = [
  "overview",
  "chunks",
  "quality",
  "metadata",
  "versions",
  "relations",
  "errors",
] as const;

/** Tab strip and active tab body of the document detail page. */
export function DocumentDetailTabs({
  ctl,
  detail,
}: Omit<DetailSectionProps, "currentStatus">) {
  const { documentId, td, activeTab, setActiveTab } = ctl;
  const direction = getLocaleDirection(useLocale());
  const listRef = useRef<HTMLDivElement>(null);
  const labels = {
    overview: td("tabOverview"),
    chunks: td("tabChunks"),
    quality: td("quality"),
    metadata: td("tabMetadata"),
    versions: td("tabVersions"),
    relations: td("tabRelations"),
    errors: td("tabErrors"),
  };

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const next = nextTabForKey(TABS, activeTab, event.key, direction);
    if (next === null) return;
    event.preventDefault();
    setActiveTab(next);
    listRef.current
      ?.querySelector<HTMLElement>(`[data-tab-id="${next}"]`)
      ?.focus();
  }

  const content: Record<(typeof TABS)[number], () => ReactNode> = {
    overview: () => (
      <div className="grid items-start gap-10 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <DocumentOverviewTab ctl={ctl} detail={detail} />
        </div>
        <DocumentLifecycleTimeline td={td} lifecycle={ctl.lifecycle} />
      </div>
    ),
    chunks: () => <DocumentChunksTab ctl={ctl} />,
    quality: () => <DocumentQualityTab ctl={ctl} detail={detail} />,
    metadata: () => (
      <DocumentMetadataPanel
        documentId={documentId}
        canEdit={ctl.capabilities.canDelete}
      />
    ),
    versions: () => (
      <section>
        <h3 className="text-app-ink text-base font-semibold">
          {td("versionHistory")}
        </h3>
        <p className="text-app-ink-muted mt-1 mb-4 text-sm">
          {td.rich("versionHistoryDescription", {
            active: (chunks) => (
              <span className="text-app-ink font-medium">{chunks}</span>
            ),
          })}
        </p>
        <DocumentVersionHistoryPanel documentId={documentId} />
      </section>
    ),
    relations: () => <DocumentRelationsTab documentId={documentId} />,
    errors: () => <DocumentErrorsTab ctl={ctl} />,
  };

  return (
    <div>
      <div
        ref={listRef}
        role="tablist"
        aria-label={detail.filename}
        onKeyDown={onKeyDown}
        className="hide-scrollbar border-app-border flex gap-6 overflow-x-auto border-b"
      >
        {TABS.map((tab) => {
          const isActive = tab === activeTab;
          return (
            <button
              key={tab}
              type="button"
              role="tab"
              id={`document-tab-${tab}`}
              data-tab-id={tab}
              aria-selected={isActive}
              aria-controls={isActive ? "document-tab-panel" : undefined}
              tabIndex={isActive ? 0 : -1}
              onClick={() => setActiveTab(tab)}
              className={clsx(
                "app-focus -mb-px shrink-0 rounded-t border-b-2 py-2.5 text-sm font-medium whitespace-nowrap",
                isActive
                  ? "border-app-accent text-app-accent"
                  : "text-app-ink-muted hover:text-app-ink border-transparent",
              )}
            >
              <span className="inline-block first-letter:uppercase">
                {labels[tab]}
              </span>
              {tab === "errors" && ctl.errorRows.length > 0 ? (
                <span className="text-app-danger ms-1.5">
                  {ctl.errorRows.length}
                </span>
              ) : null}
            </button>
          );
        })}
      </div>
      <div
        role="tabpanel"
        id="document-tab-panel"
        aria-labelledby={`document-tab-${activeTab}`}
        className="pt-6"
      >
        {content[activeTab]()}
      </div>
    </div>
  );
}
