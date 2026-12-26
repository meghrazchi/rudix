"use client";

import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import {
  SOURCE_DOT_CLASS,
  SourceMark,
  sourceStatus,
} from "@/components/connectors/source-status";
import { availableSourcesQuery } from "@/lib/queries/available-sources";

const SHOWN = 5;

const SMALL_LINK =
  "app-focus rounded px-1 text-app-ink-subtle hover:text-app-ink hover:underline";

type ConnectedSourcesProps = {
  /** Owners and admins; the backend checks it again on those pages. */
  canManage: boolean;
  onNavigate?: () => void;
};

/**
 * Connected sources under "Connectors" (ADR 0001, decision 2). It holds what
 * `GET /connectors/available` returns for this person, loads once per few
 * minutes, and a failure stays inside this list.
 */
export function ConnectedSources({
  canManage,
  onNavigate,
}: ConnectedSourcesProps) {
  const t = useTranslations("nav.shell.sources");
  const query = useQuery(availableSourcesQuery);
  const activeId = useSearchParams().get("connection_id");
  const sources = query.data?.items ?? [];

  return (
    <div className="border-app-border ms-[18px] border-s ps-2 pb-1 text-[13px]">
      {query.isLoading ? (
        <div role="status" className="space-y-2 py-2 ps-2">
          <span className="sr-only">{t("loading")}</span>
          {[0, 1].map((row) => (
            <span
              key={row}
              aria-hidden="true"
              className="bg-app-muted block h-3.5 w-32 animate-pulse rounded"
            />
          ))}
        </div>
      ) : query.isError ? (
        <p className="text-app-ink-subtle py-1.5 ps-1">
          {t("error")}{" "}
          <button
            type="button"
            onClick={() => void query.refetch()}
            className="app-focus text-app-accent rounded font-medium hover:underline"
          >
            {t("retry")}
          </button>
        </p>
      ) : sources.length === 0 ? (
        <p className="text-app-ink-subtle py-1.5 ps-1">{t("empty")}</p>
      ) : (
        <ul aria-label={t("label")}>
          {sources.slice(0, SHOWN).map((source) => {
            const status = sourceStatus(source);
            const active = source.id === activeId;
            return (
              <li key={source.id}>
                <Link
                  href={`/chat?connection_id=${encodeURIComponent(source.id)}`}
                  onClick={onNavigate}
                  aria-label={t("ask", {
                    name: source.display_name,
                    status: t(`status.${status}`),
                  })}
                  aria-current={active ? "true" : undefined}
                  title={source.display_name}
                  className={clsx(
                    "app-focus flex h-8 items-center gap-2 rounded-lg px-1.5",
                    active
                      ? "bg-app-accent-soft text-app-accent"
                      : "text-app-ink-muted hover:bg-app-muted hover:text-app-ink",
                  )}
                >
                  <SourceMark name={source.provider.display_name} />
                  <span className="min-w-0 flex-1 truncate">
                    {source.display_name}
                  </span>
                  <span
                    aria-hidden="true"
                    className={clsx(
                      "h-2 w-2 shrink-0 rounded-full",
                      SOURCE_DOT_CLASS[status],
                    )}
                  />
                </Link>
              </li>
            );
          })}
        </ul>
      )}
      {sources.length > SHOWN || canManage ? (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 py-1">
          {sources.length > SHOWN ? (
            <Link
              href="/connectors"
              onClick={onNavigate}
              className={SMALL_LINK}
            >
              {t("showAll", { count: sources.length })}
            </Link>
          ) : null}
          {canManage ? (
            <>
              <Link
                href="/admin/sources/connectors#catalog"
                onClick={onNavigate}
                className={clsx(SMALL_LINK, "inline-flex items-center gap-1")}
              >
                <Plus aria-hidden="true" className="h-3.5 w-3.5" />
                {t("add")}
              </Link>
              <Link
                href="/admin/sources/connectors"
                onClick={onNavigate}
                className={SMALL_LINK}
              >
                {t("manage")}
              </Link>
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
