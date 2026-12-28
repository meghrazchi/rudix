"use client";

import { useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { FileText, MessageSquare, Search } from "lucide-react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import { NavIcon } from "@/components/layout/shell/NavIcon";
import { useCommandSearch } from "@/components/layout/shell/use-command-search";
import type { Navigation } from "@/components/layout/shell/use-navigation";
import { Button } from "@/components/ui/Button";
import type { SupportedLocale } from "@/i18n/routing";
import { getApiErrorMessage } from "@/lib/api/errors";
import { formatRelativeTime } from "@/lib/i18n-format";
import type { NavItem } from "@/lib/navigation/definition";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

type Result = {
  id: string;
  href: string;
  icon: ReactNode;
  title: string;
  detail: string;
};

function ResultSection({
  title,
  results,
  onSelect,
}: {
  title: string;
  results: Result[];
  onSelect: () => void;
}) {
  if (results.length === 0) return null;
  return (
    <section aria-label={title} className="pb-2">
      <h2 className="text-app-ink-subtle px-3 py-1.5 text-[13px] font-medium">
        {title}
      </h2>
      <ul>
        {results.map((result) => (
          <li key={result.id}>
            <Link
              href={result.href}
              onClick={onSelect}
              data-command-result=""
              className="app-focus hover:bg-app-muted text-app-ink-subtle flex items-center gap-3 rounded-lg px-3 py-2 text-sm"
            >
              {result.icon}
              <span className="text-app-ink min-w-0 truncate">
                {result.title}
              </span>
              <span className="ms-auto hidden max-w-[45%] truncate text-[13px] sm:block">
                {result.detail}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Cmd/Ctrl+K: pages (admin ones too, by synonym), documents and chats. */
export function CommandPalette({
  navigation,
  onClose,
}: {
  navigation: Navigation;
  onClose: () => void;
}) {
  const t = useTranslations("appShell");
  const tCommon = useTranslations("common");
  const tShell = useTranslations("nav.shell");
  const locale = useLocale() as SupportedLocale;
  const [query, setQuery] = useState("");
  const panelRef = useRef<HTMLElement>(null);
  const search = useCommandSearch(navigation, query);

  useOverlayFocus({
    isOpen: true,
    containerRef: panelRef,
    onClose,
    autofocusSelector: "[data-command-autofocus='true']",
  });

  function pageDetail(item: NavItem): string {
    if (item.area === "user") return navigation.description(item.key);
    return item.key === "adminOverview"
      ? tShell("adminConsole")
      : `${tShell("adminConsole")} / ${navigation.groupLabel(item.group)}`;
  }

  /** Up and down move through the results; Enter opens the focused link. */
  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    const stops = [
      ...event.currentTarget.querySelectorAll<HTMLElement>(
        "input, [data-command-result]",
      ),
    ];
    const step = event.key === "ArrowDown" ? 1 : -1;
    const index = stops.indexOf(document.activeElement as HTMLElement);
    stops[(index + step + stops.length) % stops.length].focus();
  }

  const isEmpty =
    search.pages.length + search.documents.length + search.chats.length === 0;

  return (
    <div className="bg-app-overlay fixed inset-0 z-50 px-3 py-[10vh]">
      <div
        aria-hidden="true"
        data-testid="command-backdrop"
        className="absolute inset-0"
        onClick={onClose}
      />
      <section
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={t("commandMenuAriaLabel")}
        onKeyDown={onKeyDown}
        className="bg-app-surface text-app-ink relative mx-auto flex max-h-[70vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl shadow-xl"
      >
        <div className="border-app-border flex items-center gap-3 border-b px-4">
          <Search
            aria-hidden="true"
            className="text-app-ink-subtle h-4 w-4 shrink-0"
          />
          <input
            type="search"
            data-command-autofocus="true"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={t("searchKnowledgeBase")}
            aria-label={t("searchAriaLabel")}
            className="placeholder:text-app-ink-subtle h-12 w-full bg-transparent text-[15px] outline-none"
          />
          <Button size="sm" variant="ghost" onClick={onClose}>
            Esc
          </Button>
        </div>
        <div className="overflow-y-auto p-2">
          <ResultSection
            title={t("pages")}
            onSelect={onClose}
            results={search.pages.map((item) => ({
              id: item.key,
              href: item.href,
              icon: <NavIcon name={item.icon} />,
              title: navigation.label(item.key),
              detail: pageDetail(item),
            }))}
          />
          <ResultSection
            title={search.hasQuery ? t("documents") : t("recentDocuments")}
            onSelect={onClose}
            results={search.documents.map((item) => ({
              id: item.document_id,
              href: `/documents/${encodeURIComponent(item.document_id)}`,
              icon: (
                <FileText aria-hidden="true" className="h-4 w-4 shrink-0" />
              ),
              title: item.filename,
              detail: `${item.file_type.toUpperCase()}, ${item.status}`,
            }))}
          />
          <ResultSection
            title={t("recentChats")}
            onSelect={onClose}
            results={search.chats.map((item) => ({
              id: item.session_id,
              href: `/chat?session_id=${encodeURIComponent(item.session_id)}`,
              icon: (
                <MessageSquare
                  aria-hidden="true"
                  className="h-4 w-4 shrink-0"
                />
              ),
              title: item.title?.trim() || t("untitledSession"),
              detail: formatRelativeTime(item.updated_at, locale),
            }))}
          />
          {search.isLoading ? (
            <p role="status" className="text-app-ink-subtle px-3 py-2 text-sm">
              {t("loadingResults")}
            </p>
          ) : search.error ? (
            <div role="alert" className="px-3 py-2 text-sm">
              <p className="text-app-danger mb-2">
                {getApiErrorMessage(search.error)}
              </p>
              <Button size="sm" onClick={search.retry}>
                {tCommon("retry")}
              </Button>
            </div>
          ) : isEmpty ? (
            <p role="status" className="text-app-ink-subtle px-3 py-2 text-sm">
              {t("noResults")}
            </p>
          ) : null}
        </div>
      </section>
    </div>
  );
}
