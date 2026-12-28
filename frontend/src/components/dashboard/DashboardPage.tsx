"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { useQuery } from "@tanstack/react-query";
import { Upload } from "lucide-react";

import { FigureTile } from "@/components/admin/insights/FigureTile";
import { useFigures } from "@/components/admin/insights/use-figures";
import { BillingNotice } from "@/components/dashboard/BillingNotice";
import { DashboardTemplate } from "@/components/templates/DashboardTemplate";
import { Button } from "@/components/ui/Button";
import { SectionState } from "@/components/ui/SectionState";
import type { SupportedLocale } from "@/i18n/routing";
import { getChatStats, listChatSessions } from "@/lib/api/chat";
import { listDocuments } from "@/lib/api/documents";
import { queryKeys } from "@/lib/api/query";
import { resolveDocumentCapabilities } from "@/lib/documents-ui";
import { formatDateTime, formatRelativeTime } from "@/lib/i18n-format";
import { useAuthSession } from "@/lib/use-auth-session";

const LATEST_DOCUMENTS = {
  limit: 6,
  offset: 0,
  sort_by: "updated_at" as const,
  sort_order: "desc" as const,
};
const READY_DOCUMENTS = { status: "indexed" as const, limit: 1, offset: 0 };
const LATEST_CHATS = { limit: 6, offset: 0 };

/** Moment in words, with the full date on hover. */
function When({ value }: { value: string }) {
  const locale = useLocale() as SupportedLocale;
  return (
    <time
      dateTime={value}
      title={formatDateTime(value, locale)}
      className="text-app-ink-subtle shrink-0"
    >
      {formatRelativeTime(value, locale)}
    </time>
  );
}

function RecentList({
  id,
  title,
  href,
  linkLabel,
  children,
}: {
  id: string;
  title: string;
  href: string;
  linkLabel: string;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="min-w-0">
      <div className="mb-2 flex items-baseline justify-between gap-2">
        <h2 id={id} className="text-app-ink text-base font-semibold">
          {title}
        </h2>
        <Link
          href={href}
          className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
        >
          {linkLabel}
        </Link>
      </div>
      {children}
    </section>
  );
}

const LIST_CLASS = "border-app-border divide-app-border divide-y border-y";
const ROW_CLASS =
  "app-focus hover:bg-app-subtle flex items-baseline justify-between gap-4 rounded px-1 py-2.5 text-sm";

/** What this person asked and what is new in the documents they can see. */
export function DashboardPage() {
  const t = useTranslations("dashboard");
  const tNav = useTranslations("nav.items.insights");
  const tStatus = useTranslations("documents.status");
  const figures = useFigures();
  const { state } = useAuthSession();
  const { canUpload } = resolveDocumentCapabilities(state.session?.role);

  const stats = useQuery({
    queryKey: ["dashboard", "chat-summary"],
    queryFn: getChatStats,
  });
  const chats = useQuery({
    queryKey: ["dashboard", "recent-chat-sessions", LATEST_CHATS],
    queryFn: () => listChatSessions(LATEST_CHATS),
  });
  const documents = useQuery({
    queryKey: queryKeys.documents.list({
      ...LATEST_DOCUMENTS,
      scope: "dashboard-latest",
    }),
    queryFn: () => listDocuments(LATEST_DOCUMENTS),
  });
  const ready = useQuery({
    queryKey: queryKeys.documents.list({
      ...READY_DOCUMENTS,
      scope: "dashboard-ready",
    }),
    queryFn: () => listDocuments(READY_DOCUMENTS),
  });

  /** Zero means there is nothing yet; the tile then says how to start. */
  const count = (value: number | null | undefined) =>
    value ? figures.number(value) : null;
  const askedChats = (chats.data?.items ?? []).filter(
    (chat) => chat.message_count > 0,
  );

  return (
    <DashboardTemplate
      title={tNav("label")}
      description={tNav("description")}
      actions={
        canUpload ? (
          <Button
            href="/documents"
            icon={<Upload aria-hidden="true" className="h-4 w-4" />}
          >
            {t("uploadDocument")}
          </Button>
        ) : null
      }
      attention={<BillingNotice />}
      stats={[
        <FigureTile
          key="questions"
          label={t("figures.questions")}
          value={count(stats.data?.questions_asked)}
          emptyHint={t("empty.chats")}
          href="/chat"
          loading={stats.isPending}
          error={stats.error}
          onRetry={() => void stats.refetch()}
        />,
        <FigureTile
          key="chats"
          label={t("figures.chats")}
          value={count(stats.data?.total_sessions)}
          emptyHint={t("empty.chats")}
          href="/chat"
          loading={stats.isPending}
          error={stats.error}
          onRetry={() => void stats.refetch()}
        />,
        <FigureTile
          key="documents"
          label={t("figures.documents")}
          value={count(documents.data?.total)}
          emptyHint={t("empty.documents")}
          href="/documents"
          loading={documents.isPending}
          error={documents.error}
          onRetry={() => void documents.refetch()}
        />,
        <FigureTile
          key="ready"
          label={t("figures.ready")}
          value={count(ready.data?.total)}
          emptyHint={t("empty.documents")}
          href="/documents"
          loading={ready.isPending}
          error={ready.error}
          onRetry={() => void ready.refetch()}
        />,
      ]}
    >
      <div className="grid gap-8 lg:grid-cols-2">
        <RecentList
          id="insights-chats"
          title={t("recentChats")}
          href="/chat"
          linkLabel={t("openChat")}
        >
          <SectionState
            isLoading={chats.isPending}
            error={chats.error}
            onRetry={() => void chats.refetch()}
          >
            {askedChats.length > 0 ? (
              <ul className={LIST_CLASS}>
                {askedChats.map((chat) => (
                  <li key={chat.session_id}>
                    <Link
                      href={`/chat?session_id=${encodeURIComponent(chat.session_id)}`}
                      className={ROW_CLASS}
                    >
                      <span dir="auto" className="text-app-ink truncate">
                        {chat.title ?? t("untitledChat")}
                      </span>
                      <When value={chat.updated_at} />
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-app-ink-muted text-sm">{t("empty.chats")}</p>
            )}
          </SectionState>
        </RecentList>
        <RecentList
          id="insights-documents"
          title={t("latestDocuments.title")}
          href="/documents"
          linkLabel={t("openDocuments")}
        >
          <SectionState
            isLoading={documents.isPending}
            error={documents.error}
            onRetry={() => void documents.refetch()}
          >
            {documents.data?.items.length ? (
              <ul className={LIST_CLASS}>
                {documents.data.items.map((document) => (
                  <li key={document.document_id}>
                    <Link
                      href={`/documents?document_id=${encodeURIComponent(document.document_id)}`}
                      className={ROW_CLASS}
                    >
                      <span dir="auto" className="text-app-ink truncate">
                        {document.filename}
                      </span>
                      <span className="text-app-ink-muted flex shrink-0 items-baseline gap-3">
                        {document.status !== "indexed" &&
                        tStatus.has(document.status) ? (
                          <span
                            className={
                              document.status === "failed"
                                ? "text-app-danger"
                                : undefined
                            }
                          >
                            {tStatus(document.status)}
                          </span>
                        ) : null}
                        <When value={document.updated_at} />
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-app-ink-muted text-sm">
                {t("empty.documents")}
              </p>
            )}
          </SectionState>
        </RecentList>
      </div>
    </DashboardTemplate>
  );
}
