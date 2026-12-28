"use client";

import { ShieldCheck } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/documents/RelativeDate";
import { StatusText } from "@/components/documents/StatusText";
import { Button } from "@/components/ui/Button";
import { SectionState } from "@/components/ui/SectionState";
import {
  confirmPermissionReview,
  getPermissionReview,
  type PermissionReview,
} from "@/lib/api/connectors";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

type PermissionSnapshot = {
  scopes_granted?: string[];
  sync_direction?: string;
  retention_policy?: string;
  collection_id?: string | null;
  source_filters?: Record<string, unknown>;
};

function words(value: string): string {
  return value.replace(/_/g, " ");
}

function formatFilterValue(value: unknown): string {
  if (Array.isArray(value)) return value.map(String).join(", ");
  return value && typeof value === "object"
    ? JSON.stringify(value)
    : String(value);
}

function ReviewFacts({ review }: { review: PermissionReview }) {
  const t = useTranslations("connectors.detail.permissions");
  const snapshot = review.permission_snapshot as PermissionSnapshot;
  const scopes = snapshot.scopes_granted ?? [];
  const filters = Object.entries(snapshot.source_filters ?? {}).filter(
    ([, value]) => value !== null && value !== undefined && value !== "",
  );
  const valueText = (value: string) =>
    t.has(`values.${value}`) ? t(`values.${value}`) : words(value);
  const facts = [
    [t("syncDirection"), valueText(snapshot.sync_direction ?? "read_only")],
    [
      t("retention"),
      valueText(snapshot.retention_policy ?? "indexed_until_connector_removed"),
    ],
    [
      t("access"),
      snapshot.collection_id ? t("restrictedAccess") : t("allMembers"),
    ],
  ];
  return (
    <dl className="space-y-3">
      {facts.map(([label, value]) => (
        <div key={label}>
          <dt className="text-app-ink-subtle">{label}</dt>
          <dd className="text-app-ink mt-0.5">{value}</dd>
        </div>
      ))}
      {scopes.length > 0 ? (
        <div>
          <dt className="text-app-ink-subtle">{t("grantedScopes")}</dt>
          {scopes.map((scope) => (
            <dd
              key={scope}
              className="text-app-ink mt-0.5 font-mono text-xs leading-5 break-all"
            >
              <bdi>{scope}</bdi>
            </dd>
          ))}
        </div>
      ) : null}
      {filters.length > 0 ? (
        <div>
          <dt className="text-app-ink-subtle">{t("sourceFilters")}</dt>
          {filters.map(([key, value]) => (
            <dd key={key} className="text-app-ink mt-0.5 break-words">
              <span>{words(key)}:</span> <bdi>{formatFilterValue(value)}</bdi>
            </dd>
          ))}
        </div>
      ) : null}
    </dl>
  );
}

/** What the connector may read, confirmed by an admin before it syncs. */
export function ConnectorPermissionReviewPanel({
  connectionId,
}: {
  connectionId: string;
}) {
  const t = useTranslations("connectors.detail.permissions");
  const queryClient = useQueryClient();
  const queryKey = queryKeys.connectorPermissionReview(connectionId);
  const query = useQuery({
    queryKey,
    queryFn: () => getPermissionReview(connectionId),
  });
  const confirmation = useMutation({
    mutationFn: () => confirmPermissionReview(connectionId),
    onSuccess: (review) => queryClient.setQueryData(queryKey, review),
  });
  const review = query.data;

  return (
    <section aria-labelledby="permission-review-title" className="text-sm">
      <h2
        id="permission-review-title"
        className="text-app-ink mb-3 text-base font-semibold"
      >
        {t("title")}
      </h2>
      <SectionState
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
      >
        {review ? (
          <div className="space-y-5">
            {review.is_confirmed ? (
              <p className="text-app-ink-muted">
                {t("permissionsConfirmed")}
                {review.reviewed_at ? (
                  <>
                    {", "}
                    <RelativeDate value={review.reviewed_at} />
                  </>
                ) : null}
              </p>
            ) : (
              <StatusText tone="warning" label={t("pending")} />
            )}
            {review.is_broad_scope && !review.is_confirmed ? (
              <div>
                <p className="text-app-ink font-medium">{t("broadTitle")}</p>
                <p className="text-app-ink-muted mt-0.5">
                  {t("broadDescription")}
                </p>
              </div>
            ) : null}
            {review.scope_warnings.length > 0 ? (
              <ul aria-label={t("scopeWarnings")} className="space-y-3">
                {review.scope_warnings.map((warning) => (
                  <li key={`${warning.code}:${warning.scope}`}>
                    <StatusText
                      tone="warning"
                      label={
                        t.has(`warningTypes.${warning.code}`)
                          ? t(`warningTypes.${warning.code}`)
                          : warning.code
                      }
                    />
                    <p className="text-app-ink-muted">{warning.message}</p>
                    {warning.scope ? (
                      <p className="text-app-ink-muted font-mono text-xs break-all">
                        <bdi>{warning.scope}</bdi>
                      </p>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : null}
            <ReviewFacts review={review} />
            {review.is_confirmed ? null : (
              <div className="space-y-2">
                {confirmation.error ? (
                  <p role="alert" className="text-app-danger">
                    {getApiErrorMessage(confirmation.error)}
                  </p>
                ) : null}
                <Button
                  data-testid="confirm-permission-review"
                  icon={<ShieldCheck aria-hidden="true" className="h-4 w-4" />}
                  loading={confirmation.isPending}
                  onClick={() => confirmation.mutate()}
                >
                  {t("confirmAction")}
                </Button>
                <p className="text-app-ink-muted">{t("blockedDescription")}</p>
              </div>
            )}
          </div>
        ) : null}
      </SectionState>
    </section>
  );
}
