"use client";

import { useMemo, useState } from "react";
import { ExternalLink } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Input } from "@/components/ui/Input";
import { Drawer } from "@/components/ui/Overlay";
import { isExternalHref, resolveHelpMenuItems } from "@/lib/top-bar";
import type { HelpTopic } from "@/lib/help-center-context";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { useFeatureFlags } from "@/lib/use-feature-flags";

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

const ROW =
  "app-focus border-app-border hover:bg-app-subtle flex w-full items-center justify-between gap-3 rounded-lg border px-4 py-3 text-start font-medium";
const HEADING = "text-app-ink-muted font-medium";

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
  const [query, setQuery] = useState("");
  const [diagnosticConsent, setDiagnosticConsent] = useState(false);
  const [copied, setCopied] = useState(false);
  const t = useTranslations("help");
  const externalHelpItems = useMemo(() => resolveHelpMenuItems(), []);

  const { flags } = useFeatureFlags();
  const automations = flags.automations === true;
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
      ...(automations
        ? [
            {
              id: "automations",
              topic: "automations" as const,
              title: t("articles.automations.title"),
              description: t("articles.automations.description"),
              href: "/automations",
            },
          ]
        : []),
      {
        id: "users",
        topic: "manage-users",
        title: t("articles.users.title"),
        description: t("articles.users.description"),
        href: "/admin",
      },
    ],
    [automations, t],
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

  return (
    <Drawer open={isOpen} onClose={onClose} title={t("helpCenterTitle")}>
      <div className="space-y-6 pt-1">
        <Input
          type="search"
          data-overlay-autofocus="true"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={t("searchPlaceholder")}
          aria-label={t("searchAriaLabel")}
        />

        <section className="space-y-2">
          <h3 className={HEADING}>{t("topicsLabel")}</h3>
          {filtered.length === 0 ? (
            <p className="text-app-ink-subtle">{t("noArticles")}</p>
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
                      className={`app-focus hover:bg-app-subtle block rounded-lg border px-4 py-3 ${
                        highlighted
                          ? "border-app-accent bg-app-accent-soft"
                          : "border-app-border"
                      }`}
                    >
                      <p className="font-medium">{article.title}</p>
                      <p className="text-app-ink-subtle mt-0.5">
                        {article.description}
                      </p>
                    </Link>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section className="space-y-2">
          <h3 className={HEADING}>{t("resourcesLabel")}</h3>
          <button
            type="button"
            onClick={() => {
              onClose();
              onOpenShortcuts();
            }}
            className={ROW}
          >
            {t("keyboardShortcutsTitle")}
            <kbd className="border-app-border bg-app-subtle rounded border px-1.5 py-0.5 text-xs font-semibold">
              ?
            </kbd>
          </button>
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
                  className={ROW}
                >
                  {item.label}
                  {external ? (
                    <ExternalLink
                      aria-hidden="true"
                      className="text-app-ink-subtle h-4 w-4 shrink-0"
                    />
                  ) : null}
                </Link>
              );
            })}
        </section>

        <section className="space-y-2">
          <h3 className={HEADING}>{t("supportLabel")}</h3>
          <Checkbox
            label={t("includeDiagnosticInfo")}
            checked={diagnosticConsent}
            onChange={(event) => {
              setDiagnosticConsent(event.target.checked);
              setCopied(false);
            }}
          />
          {diagnosticConsent ? (
            <div className="bg-app-subtle space-y-2 rounded-lg p-3">
              <p className="text-app-ink-subtle">{t("diagnosticInfoNote")}</p>
              <code
                dir="ltr"
                className="text-app-ink-muted block font-mono text-xs break-all"
              >
                {buildDiagnosticText(session)}
              </code>
              <Button size="sm" onClick={() => void copyDiagnosticInfo()}>
                {copied ? t("copied") : t("copyDiagnosticInfo")}
              </Button>
            </div>
          ) : null}
        </section>
      </div>
    </Drawer>
  );
}
