"use client";

import { useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { useOverlayFocus } from "@/lib/use-overlay-focus";
import { isExternalHref, resolveHelpMenuItems } from "@/lib/top-bar";
import type { HelpTopic } from "@/lib/help-center-context";
import type { AuthenticatedSession } from "@/lib/auth-session";

type Article = {
  id: string;
  topic: HelpTopic;
  title: string;
  description: string;
  href: string;
};

function buildDiagnosticText(session: AuthenticatedSession): string {
  const orgId = (session.organizationId ?? "").slice(0, 8);
  const browser =
    typeof navigator !== "undefined" ? navigator.userAgent.slice(0, 80) : "—";
  return `org:${orgId}… role:${session.role} ua:${browser}`;
}

type HelpCenterDrawerProps = {
  isOpen: boolean;
  onClose: () => void;
  initialTopic?: HelpTopic | null;
  onOpenShortcuts: () => void;
  session: AuthenticatedSession;
};

export function HelpCenterDrawer({
  isOpen,
  onClose,
  initialTopic,
  onOpenShortcuts,
  session,
}: HelpCenterDrawerProps) {
  const containerRef = useRef<HTMLAnchorElement | HTMLElement | null>(null);
  const [query, setQuery] = useState("");
  const [diagnosticConsent, setDiagnosticConsent] = useState(false);
  const [copied, setCopied] = useState(false);
  const t = useTranslations("help");
  const externalHelpItems = useMemo(() => resolveHelpMenuItems(), []);

  useOverlayFocus({
    isOpen,
    containerRef: containerRef as React.RefObject<HTMLElement | null>,
    onClose,
    autofocusSelector: "[data-overlay-autofocus='true']",
    lockBodyScroll: true,
  });

  const articles: Article[] = useMemo(
    () => [
      {
        id: "upload",
        topic: "upload-documents",
        title: t("articles.upload.title"),
        description: t("articles.upload.description"),
        href: "/documents",
      },
      {
        id: "chat",
        topic: "chat-ask",
        title: t("articles.chat.title"),
        description: t("articles.chat.description"),
        href: "/chat",
      },
      {
        id: "multilingual",
        topic: "multilingual",
        title: t("articles.multilingual.title"),
        description: t("articles.multilingual.description"),
        href: "/user/profile",
      },
      {
        id: "citations",
        topic: "verify-citations",
        title: t("articles.citations.title"),
        description: t("articles.citations.description"),
        href: "/chat",
      },
      {
        id: "collections",
        topic: "manage-collections",
        title: t("articles.collections.title"),
        description: t("articles.collections.description"),
        href: "/collections",
      },
      {
        id: "evaluations",
        topic: "run-evaluations",
        title: t("articles.evaluations.title"),
        description: t("articles.evaluations.description"),
        href: "/evaluations",
      },
      {
        id: "pipeline",
        topic: "rag-pipeline",
        title: t("articles.pipeline.title"),
        description: t("articles.pipeline.description"),
        href: "/rag-pipeline",
      },
      {
        id: "connectors",
        topic: "manage-connectors",
        title: t("articles.connectors.title"),
        description: t("articles.connectors.description"),
        href: "/connectors",
      },
      {
        id: "agents",
        topic: "agent-workspace",
        title: t("articles.agents.title"),
        description: t("articles.agents.description"),
        href: "/workspace/agent",
      },
      {
        id: "users",
        topic: "manage-users",
        title: t("articles.users.title"),
        description: t("articles.users.description"),
        href: "/admin",
      },
    ],
    [t],
  );

  const filtered = useMemo(() => {
    const tokens = query
      .trim()
      .toLowerCase()
      .split(/\s+/)
      .filter((s) => s.length > 0);
    if (tokens.length === 0) return articles;
    return articles.filter((a) =>
      tokens.every(
        (tok) =>
          a.title.toLowerCase().includes(tok) ||
          a.description.toLowerCase().includes(tok),
      ),
    );
  }, [articles, query]);

  async function copyDiagnosticInfo(): Promise<void> {
    const text = buildDiagnosticText(session);
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // clipboard not available
    }
  }

  if (!isOpen) return null;

  return (
    <div className="bg-app-overlay fixed inset-0 z-50" onClick={onClose}>
      <aside
        ref={containerRef as React.RefObject<HTMLElement>}
        role="dialog"
        aria-modal="true"
        aria-label={t("helpCenterTitle")}
        className="border-app-border bg-app-surface absolute end-0 top-0 flex h-full w-full max-w-sm flex-col border-s shadow-2xl sm:max-w-md"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="border-app-border flex shrink-0 items-center justify-between border-b px-5 py-4">
          <h2 className="text-app-ink text-lg font-semibold">
            {t("helpCenterTitle")}
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label={t("close")}
            className="border-app-border text-app-ink hover:bg-app-muted focus-visible:ring-app-accent rounded border px-2 py-1 text-xs font-semibold focus-visible:ring-2 focus-visible:outline-none"
          >
            Esc
          </button>
        </div>

        {/* Search */}
        <div className="border-app-border shrink-0 border-b px-5 py-3">
          <input
            type="search"
            data-overlay-autofocus="true"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t("searchPlaceholder")}
            aria-label={t("searchAriaLabel")}
            className="border-app-border bg-app-subtle text-app-ink placeholder:text-app-ink-subtle focus:border-app-accent w-full rounded-lg border px-3 py-2 text-sm focus:outline-none"
          />
        </div>

        {/* Articles */}
        <div className="flex-1 overflow-auto px-5 py-4">
          <p className="text-app-ink-muted mb-3 text-[11px] font-semibold tracking-[0.12em] uppercase">
            {t("topicsLabel")}
          </p>

          {filtered.length === 0 ? (
            <p className="border-app-border bg-app-subtle text-app-ink-subtle rounded-lg border px-3 py-2 text-sm">
              {t("noArticles")}
            </p>
          ) : (
            <ul className="space-y-2">
              {filtered.map((article) => {
                const highlighted =
                  article.topic === initialTopic && query.trim() === "";
                return (
                  <li key={article.id}>
                    <Link
                      href={article.href}
                      onClick={onClose}
                      className={`hover:bg-app-subtle focus-visible:ring-app-accent block rounded-lg border px-4 py-3 text-left transition focus-visible:ring-2 focus-visible:outline-none ${
                        highlighted
                          ? "border-app-accent bg-app-accent-soft"
                          : "border-app-border bg-app-subtle"
                      }`}
                    >
                      <p className="text-app-ink text-sm font-semibold">
                        {article.title}
                      </p>
                      <p className="text-app-ink-subtle mt-0.5 text-xs">
                        {article.description}
                      </p>
                    </Link>
                  </li>
                );
              })}
            </ul>
          )}

          {/* Keyboard shortcuts entry */}
          <div className="border-app-border mt-6 space-y-2 border-t pt-4">
            <p className="text-app-ink-muted text-[11px] font-semibold tracking-[0.12em] uppercase">
              {t("resourcesLabel")}
            </p>

            <button
              type="button"
              onClick={() => {
                onClose();
                onOpenShortcuts();
              }}
              className="border-app-border bg-app-subtle hover:bg-app-muted focus-visible:ring-app-accent flex w-full items-center justify-between rounded-lg border px-4 py-3 text-left transition focus-visible:ring-2 focus-visible:outline-none"
            >
              <span className="text-app-ink text-sm font-semibold">
                {t("keyboardShortcutsTitle")}
              </span>
              <kbd className="border-app-border text-app-accent bg-app-surface rounded border px-1.5 py-0.5 text-[11px] font-semibold">
                ?
              </kbd>
            </button>

            {/* External links: docs, support, readme */}
            {externalHelpItems
              .filter((item) => item.id !== "shortcuts")
              .map((item) => {
                const external = isExternalHref(item.href);
                return (
                  <Link
                    key={item.id}
                    href={item.href}
                    onClick={onClose}
                    target={external ? "_blank" : undefined}
                    rel={external ? "noreferrer noopener" : undefined}
                    className="border-app-border bg-app-subtle hover:bg-app-muted focus-visible:ring-app-accent flex items-center justify-between rounded-lg border px-4 py-3 transition focus-visible:ring-2 focus-visible:outline-none"
                  >
                    <span className="text-app-ink text-sm font-semibold">
                      {item.label}
                    </span>
                    {external && (
                      <span
                        aria-hidden="true"
                        className="material-symbols-outlined text-app-ink-subtle text-[16px]"
                      >
                        open_in_new
                      </span>
                    )}
                  </Link>
                );
              })}
          </div>

          {/* Support section with opt-in diagnostic metadata */}
          <div className="border-app-border mt-6 space-y-2 border-t pt-4">
            <p className="text-app-ink-muted text-[11px] font-semibold tracking-[0.12em] uppercase">
              {t("supportLabel")}
            </p>

            <label className="text-app-ink flex cursor-pointer items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={diagnosticConsent}
                onChange={(e) => {
                  setDiagnosticConsent(e.target.checked);
                  setCopied(false);
                }}
                className="border-app-border text-app-accent focus:ring-app-accent rounded"
              />
              {t("includeDiagnosticInfo")}
            </label>

            {diagnosticConsent && (
              <div className="border-app-border bg-app-subtle rounded-lg border px-3 py-2">
                <p className="text-app-ink-subtle mb-1.5 text-[11px]">
                  {t("diagnosticInfoNote")}
                </p>
                <code className="text-app-ink-muted block font-mono text-[11px] break-all">
                  {buildDiagnosticText(session)}
                </code>
                <button
                  type="button"
                  onClick={() => void copyDiagnosticInfo()}
                  className="border-app-border text-app-accent hover:bg-app-subtle focus-visible:ring-app-accent bg-app-surface mt-2 rounded border px-2 py-1 text-[11px] font-semibold focus-visible:ring-2 focus-visible:outline-none"
                >
                  {copied ? t("copied") : t("copyDiagnosticInfo")}
                </button>
              </div>
            )}
          </div>
        </div>
      </aside>
    </div>
  );
}
