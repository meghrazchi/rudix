"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { Settings } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  getUnreadCount,
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
  markNotificationUnread,
  type NotificationEventType,
  type NotificationResponse,
  type NotificationSeverity,
} from "@/lib/api/notification-center";
import { queryKeys } from "@/lib/api/query";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";
import { isExternalHref } from "@/lib/public-site/links";

const NotificationPreferences = dynamic(
  () =>
    import("@/components/layout/NotificationPreferences").then(
      (module) => module.NotificationPreferences,
    ),
  { ssr: false },
);

// ---------------------------------------------------------------------------
// Severity styling
// ---------------------------------------------------------------------------

function severityBadgeClass(severity: NotificationSeverity): string {
  switch (severity) {
    case "error":
      return "bg-app-danger-soft text-app-danger";
    case "warning":
      return "bg-app-warning-soft text-app-warning";
    default:
      return "bg-app-subtle text-app-accent";
  }
}

function eventIcon(eventType: NotificationEventType): string {
  switch (eventType) {
    case "upload_indexed":
      return "check_circle";
    case "upload_failed":
      return "error";
    case "evaluation_complete":
      return "fact_check";
    case "evaluation_failed":
      return "cancel";
    case "invite_received":
      return "person_add";
    case "security_warning":
      return "security";
    case "quota_warning":
      return "warning";
    case "connector_sync_issue":
      return "sync_problem";
    case "automation_result":
      return "update";
    case "automation_paused":
      return "hourglass_empty";
    default:
      return "notifications";
  }
}

function eventIconColor(eventType: NotificationEventType): string {
  switch (eventType) {
    case "upload_failed":
    case "evaluation_failed":
      return "text-app-danger";
    case "security_warning":
    case "quota_warning":
    case "connector_sync_issue":
    case "automation_paused":
      return "text-app-warning";
    default:
      return "text-app-accent";
  }
}

function getRelativeTime(
  value: string,
): { unit: "minute" | "hour"; count: number } | Date | null {
  const parsed = Date.parse(value);
  if (Number.isNaN(parsed)) return null;
  const diff = Date.now() - parsed;
  const minutes = Math.floor(diff / 60_000);
  if (minutes < 1) return { unit: "minute", count: 0 };
  if (minutes < 60) return { unit: "minute", count: minutes };
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return { unit: "hour", count: hours };
  return new Date(parsed);
}

// ---------------------------------------------------------------------------
// Notification item
// ---------------------------------------------------------------------------

function NotificationItem({
  notification,
  onMarkRead,
  onMarkUnread,
  onNavigate,
}: {
  notification: NotificationResponse;
  onMarkRead: (id: string) => void;
  onMarkUnread: (id: string) => void;
  onNavigate: () => void;
}) {
  const t = useTranslations("notificationCenter");
  const format = useFormatter();
  const isExternal = notification.href
    ? isExternalHref(notification.href)
    : false;

  const content = (
    <div className="flex min-w-0 flex-1 items-start gap-3">
      <span
        aria-hidden="true"
        className={`material-symbols-outlined mt-0.5 shrink-0 text-[18px] ${eventIconColor(notification.event_type)}`}
        style={{ fontVariationSettings: "'FILL' 1" }}
      >
        {eventIcon(notification.event_type)}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-start justify-between gap-2">
          <p
            className={`truncate text-sm font-semibold ${notification.is_read ? "text-app-ink-subtle" : "text-app-ink"}`}
          >
            {notification.title}
          </p>
          <span
            className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${severityBadgeClass(notification.severity)}`}
          >
            {t(`severity.${notification.severity}`)}
          </span>
        </div>
        {notification.message ? (
          <p className="text-app-ink-muted mt-0.5 text-xs">
            {notification.message}
          </p>
        ) : null}
        <p className="text-app-ink-subtle mt-1 text-xs">
          {(() => {
            const relativeTime = getRelativeTime(notification.created_at);
            if (!relativeTime) return notification.created_at;
            if (relativeTime instanceof Date) {
              return format.dateTime(relativeTime, { dateStyle: "medium" });
            }
            if (relativeTime.count === 0) return t("justNow");
            return relativeTime.unit === "minute"
              ? t("minutesAgo", { count: relativeTime.count })
              : t("hoursAgo", { count: relativeTime.count });
          })()}
        </p>
      </div>
    </div>
  );

  return (
    <li
      className={`group relative rounded-lg border p-3 transition-colors ${
        notification.is_read
          ? "border-app-border bg-app-surface"
          : "border-app-border bg-app-subtle"
      }`}
    >
      {notification.href ? (
        <Link
          href={notification.href}
          role="menuitem"
          onClick={onNavigate}
          target={isExternal ? "_blank" : undefined}
          rel={isExternal ? "noreferrer noopener" : undefined}
          className="flex items-start hover:opacity-80"
        >
          {content}
        </Link>
      ) : (
        <div className="flex items-start">{content}</div>
      )}

      <div className="mt-2 flex justify-end gap-1">
        {notification.is_read ? (
          <button
            type="button"
            onClick={() => onMarkUnread(notification.notification_id)}
            className="text-app-ink-subtle hover:bg-app-subtle hover:text-app-accent app-focus rounded px-1.5 py-0.5 text-xs font-medium"
          >
            {t("markUnread")}
          </button>
        ) : (
          <button
            type="button"
            onClick={() => onMarkRead(notification.notification_id)}
            className="text-app-ink-subtle hover:bg-app-subtle hover:text-app-accent app-focus rounded px-1.5 py-0.5 text-xs font-medium"
          >
            {t("markRead")}
          </button>
        )}
      </div>
    </li>
  );
}

// ---------------------------------------------------------------------------
// Main NotificationCenter
// ---------------------------------------------------------------------------

const PAGE_SIZE = 20;

export type NotificationCenterHandle = {
  unreadCount: number;
};

export function NotificationCenter({
  isOpen,
  onNavigate,
}: {
  isOpen: boolean;
  onNavigate: () => void;
}) {
  const t = useTranslations("notificationCenter");
  const queryClient = useQueryClient();
  const [showPreferences, setShowPreferences] = useState(false);
  const [offset, setOffset] = useState(0);

  const listInterval = useRealtimeAwareInterval(isOpen ? 30_000 : false);
  const notificationsQuery = useQuery({
    queryKey: queryKeys.notifications.list({ limit: PAGE_SIZE, offset }),
    queryFn: () => listNotifications({ limit: PAGE_SIZE, offset }),
    enabled: isOpen,
    refetchInterval: listInterval,
    refetchIntervalInBackground: false,
  });

  const markReadMutation = useMutation({
    mutationFn: markNotificationRead,
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.notifications.all,
      });
    },
  });

  const markUnreadMutation = useMutation({
    mutationFn: markNotificationUnread,
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.notifications.all,
      });
    },
  });

  const markAllReadMutation = useMutation({
    mutationFn: markAllNotificationsRead,
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: queryKeys.notifications.all,
      });
    },
  });

  const data = notificationsQuery.data;
  const total = data?.total ?? 0;
  const hasMore = offset + PAGE_SIZE < total;
  const hasPrev = offset > 0;

  if (!isOpen) return null;

  return (
    <div
      role="menu"
      aria-label={t("menuAriaLabel")}
      className="border-app-border bg-app-surface absolute end-0 z-50 mt-2 w-[min(380px,calc(100vw-1rem))] max-w-[calc(100vw-1rem)] rounded-lg border shadow-xl"
    >
      {/* Header */}
      <div className="border-app-border flex items-center justify-between border-b px-4 py-3">
        <div className="flex items-center gap-2">
          <p className="text-app-ink text-sm font-semibold">{t("title")}</p>
          {data && data.unread_count > 0 ? (
            <span className="bg-app-danger text-app-on-accent inline-flex min-w-5 justify-center rounded-full px-1.5 py-0.5 text-xs font-semibold">
              {data.unread_count}
            </span>
          ) : null}
        </div>
        <div className="flex items-center gap-1">
          {data && data.unread_count > 0 ? (
            <button
              type="button"
              onClick={() => markAllReadMutation.mutate()}
              disabled={markAllReadMutation.isPending}
              className="text-app-accent app-focus hover:bg-app-subtle rounded px-2 py-1 text-xs font-semibold disabled:opacity-50"
            >
              {t("markAllRead")}
            </button>
          ) : null}
          <button
            type="button"
            onClick={() => setShowPreferences((prev) => !prev)}
            aria-label={t("preferences")}
            className="app-focus text-app-ink-subtle hover:bg-app-subtle rounded p-1"
          >
            <Settings aria-hidden="true" className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Preferences panel */}
      {showPreferences ? (
        <div className="border-app-border border-b px-4 py-3">
          <NotificationPreferences onClose={() => setShowPreferences(false)} />
        </div>
      ) : null}

      {/* Body */}
      <div className="max-h-[420px] overflow-y-auto p-3">
        {notificationsQuery.isLoading ? (
          <p className="text-app-ink-subtle py-4 text-center text-sm">
            {t("loading")}
          </p>
        ) : notificationsQuery.isError ? (
          <div className="bg-app-danger-soft space-y-2 rounded-lg p-3">
            <p className="text-app-danger text-sm">{t("loadError")}</p>
            <button
              type="button"
              data-menu-autofocus="true"
              onClick={() => void notificationsQuery.refetch()}
              className="border-app-danger text-app-danger hover:bg-app-danger-soft bg-app-surface rounded border px-2 py-1 text-xs font-semibold"
            >
              {t("retry")}
            </button>
          </div>
        ) : !data || data.items.length === 0 ? (
          <p
            data-menu-autofocus="true"
            className="text-app-ink-subtle py-6 text-center text-sm"
          >
            {t("empty")}
          </p>
        ) : (
          <ul className="space-y-2">
            {data.items.map((n) => (
              <NotificationItem
                key={n.notification_id}
                notification={n}
                onMarkRead={(id) => markReadMutation.mutate(id)}
                onMarkUnread={(id) => markUnreadMutation.mutate(id)}
                onNavigate={onNavigate}
              />
            ))}
          </ul>
        )}
      </div>

      {/* Pagination */}
      {total > PAGE_SIZE ? (
        <div className="border-app-border flex items-center justify-between border-t px-4 py-2">
          <button
            type="button"
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            disabled={!hasPrev}
            className="text-app-accent app-focus hover:bg-app-subtle rounded px-2 py-1 text-xs font-semibold disabled:opacity-30"
          >
            {t("newer")}
          </button>
          <span className="text-app-ink-subtle text-xs">
            {t("paginationRange", {
              start: offset + 1,
              end: Math.min(offset + PAGE_SIZE, total),
              total,
            })}
          </span>
          <button
            type="button"
            onClick={() => setOffset(offset + PAGE_SIZE)}
            disabled={!hasMore}
            className="text-app-accent app-focus hover:bg-app-subtle rounded px-2 py-1 text-xs font-semibold disabled:opacity-30"
          >
            {t("older")}
          </button>
        </div>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Lightweight hook for the always-on unread count badge (polling)
// ---------------------------------------------------------------------------

export function useNotificationUnreadCount(): number {
  const refetchInterval = useRealtimeAwareInterval(30_000);
  const query = useQuery({
    queryKey: queryKeys.notifications.unreadCount,
    queryFn: getUnreadCount,
    refetchInterval,
    refetchIntervalInBackground: false,
    staleTime: 15_000,
  });
  return query.data?.unread_count ?? 0;
}
