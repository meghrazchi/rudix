"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useTranslations } from "next-intl";

import {
  getMyNotificationPreferences,
  updateMyNotificationPreference,
  type EmailEventType,
  type NotificationPreference,
  type NotificationPreferences as PreferencesResponse,
} from "@/lib/api/admin-email";
import { queryKeys } from "@/lib/api/query";

// Email categories grouped for display (R09-06, v090-C1). Types the API returns that are not
// listed here still show, under "other", so a new server category is never hidden.
const PREFERENCE_GROUPS: ReadonlyArray<{
  labelKey: "documents" | "automations" | "teamSecurity" | "account";
  keys: readonly EmailEventType[];
}> = [
  {
    labelKey: "documents",
    keys: ["upload_indexed", "upload_failed", "connector_sync_failed"],
  },
  { labelKey: "automations", keys: ["automation_result"] },
  {
    labelKey: "teamSecurity",
    keys: [
      "invite_received",
      "invitation_accepted",
      "security_alert",
      "quota_warning",
      "billing_warning",
    ],
  },
  {
    labelKey: "account",
    keys: [
      "account_welcome",
      "onboarding_reminder",
      "email_verification",
      "password_reset",
      "password_changed",
      "mfa_changed",
      "account_locked",
      "api_key_created",
      "email_changed",
      "role_changed",
      "account_deactivated",
      "account_reactivated",
      "member_removed",
      "account_deleted",
    ],
  },
];

const GROUPED = new Set<string>(
  PREFERENCE_GROUPS.flatMap((group) => group.keys),
);

function PreferenceRow({
  item,
  pending,
  onToggle,
}: {
  item: NotificationPreference;
  pending: boolean;
  onToggle: (item: NotificationPreference, enabled: boolean) => void;
}) {
  const t = useTranslations("notificationCenter");
  const known = GROUPED.has(item.event_type);
  const label = known ? t(`emailEvents.${item.event_type}`) : item.event_type;
  return (
    <label
      className={`text-app-ink flex items-center gap-2 rounded px-2 py-1 text-xs ${
        item.mandatory ? "cursor-not-allowed opacity-70" : "cursor-pointer"
      }`}
    >
      <input
        type="checkbox"
        checked={item.email_enabled}
        disabled={item.mandatory || pending}
        aria-describedby={
          item.mandatory ? "notification-mandatory-hint" : undefined
        }
        onChange={(event) => onToggle(item, event.target.checked)}
        className="accent-app-accent"
      />
      <span className="flex-1">{label}</span>
      {item.mandatory ? (
        <span className="text-app-accent text-xs font-semibold">
          {t("mandatoryBadge")}
        </span>
      ) : null}
    </label>
  );
}

export function NotificationPreferences({ onClose }: { onClose: () => void }) {
  const t = useTranslations("notificationCenter");
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: queryKeys.adminEmail.preferences,
    queryFn: getMyNotificationPreferences,
  });
  const mutation = useMutation({
    mutationFn: ({
      item,
      enabled,
    }: {
      item: NotificationPreference;
      enabled: boolean;
    }) =>
      updateMyNotificationPreference(
        item.event_type as EmailEventType,
        enabled,
      ),
    onSuccess: (saved) => {
      queryClient.setQueryData<PreferencesResponse>(
        queryKeys.adminEmail.preferences,
        (current) =>
          current
            ? {
                items: current.items.map((item) =>
                  item.event_type === saved.event_type
                    ? { ...item, ...saved }
                    : item,
                ),
              }
            : current,
      );
    },
  });

  const items = query.data?.items ?? [];
  const byType = new Map(items.map((item) => [item.event_type, item]));
  const other = items.filter((item) => !GROUPED.has(item.event_type));
  const groups = [
    ...PREFERENCE_GROUPS.map((group) => ({
      labelKey: group.labelKey as string,
      items: group.keys
        .map((key) => byType.get(key))
        .filter((item): item is NotificationPreference => Boolean(item)),
    })),
    { labelKey: "other", items: other },
  ].filter((group) => group.items.length > 0);
  const toggle = (item: NotificationPreference, enabled: boolean) =>
    mutation.mutate({ item, enabled });

  return (
    <div className="space-y-3 p-1">
      <div className="flex items-center justify-between">
        <p className="text-app-ink text-sm font-semibold">{t("preferences")}</p>
        <button
          type="button"
          onClick={onClose}
          className="app-focus text-app-ink-subtle hover:bg-app-subtle rounded p-1"
          aria-label={t("closePreferences")}
        >
          <X aria-hidden="true" className="h-4 w-4" />
        </button>
      </div>
      <p className="text-app-ink-subtle text-xs">
        {t("preferencesDescription")}
      </p>
      {query.isLoading ? (
        <p className="text-app-ink-subtle text-xs">{t("preferencesLoading")}</p>
      ) : query.isError ? (
        <div className="space-y-1">
          <p role="alert" className="text-app-danger text-xs">
            {t("preferencesLoadError")}
          </p>
          <button
            type="button"
            onClick={() => void query.refetch()}
            className="text-app-accent hover:bg-app-subtle rounded px-2 py-1 text-xs font-semibold"
          >
            {t("retry")}
          </button>
        </div>
      ) : (
        groups.map((group) => (
          <div key={group.labelKey}>
            <p className="text-app-ink-muted mb-1 text-xs font-medium">
              {t(`groups.${group.labelKey}`)}
            </p>
            <div className="space-y-1">
              {group.items.map((item) => (
                <PreferenceRow
                  key={item.event_type}
                  item={item}
                  pending={mutation.isPending}
                  onToggle={toggle}
                />
              ))}
            </div>
          </div>
        ))
      )}
      {mutation.isError ? (
        <p role="alert" className="text-app-danger text-xs">
          {t("preferencesSaveError")}
        </p>
      ) : null}
      {items.some((item) => item.mandatory) ? (
        <p
          id="notification-mandatory-hint"
          className="bg-app-subtle text-app-ink-subtle rounded-md px-3 py-2 text-xs"
        >
          {t("mandatoryHint")}
        </p>
      ) : null}
    </div>
  );
}
