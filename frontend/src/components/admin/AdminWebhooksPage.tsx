"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { AdminPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import type { MenuAction } from "@/components/admin/kit/RowMenu";
import { SecretDialog } from "@/components/admin/kit/SecretDialog";
import { When } from "@/components/admin/kit/When";
import { DeliveryLog } from "@/components/admin/webhooks/DeliveryLog";
import { useEventName } from "@/components/admin/webhooks/events";
import { WebhookForm } from "@/components/admin/webhooks/WebhookForm";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { TableColumn } from "@/components/ui/table/types";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  deleteWebhook,
  listWebhooks,
  rotateWebhookSecret,
  testWebhook,
  type Webhook,
  type WebhookDelivery,
} from "@/lib/api/webhooks";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { usePermissions } from "@/lib/use-permissions";

const webhookId = (webhook: Webhook) => webhook.id;
const webhookName = (webhook: Webhook) => webhook.name;

type Panel =
  | { kind: "form"; webhook: Webhook | null }
  | { kind: "log" | "rotate" | "delete"; webhook: Webhook };

export function AdminWebhooksPage() {
  const t = useTranslations("adminWebhooks");
  const eventName = useEventName();
  const { hasPermission } = usePermissions();
  const canList = hasPermission("webhooks:list");
  const canManage =
    hasPermission("webhooks:create") && hasPermission("webhooks:delete");

  const [panel, setPanel] = useState<Panel | null>(null);
  const close = () => setPanel(null);
  // Only while the dialog is open.
  const [secret, setSecret] = useState<string | null>(null);

  const queryClient = useQueryClient();
  const webhooksQuery = useQuery({
    queryKey: queryKeys.admin.webhooks,
    queryFn: listWebhooks,
    enabled: canList,
  });
  const reload = () =>
    void queryClient.invalidateQueries({ queryKey: queryKeys.admin.webhooks });
  const deleteMutation = useMutation({
    mutationFn: deleteWebhook,
    onSuccess: () => {
      reload();
      close();
    },
  });
  const rotateMutation = useMutation({
    mutationFn: rotateWebhookSecret,
    onSuccess: (created) => {
      reload();
      close();
      setSecret(created.raw_secret);
    },
    // The answer holds the secret, so it must not stay in the cache.
    gcTime: 0,
  });
  const testMutation = useMutation({
    mutationFn: (webhook: Webhook) => testWebhook(webhook.id),
    onSuccess: reload,
  });

  const columns = useMemo<TableColumn<Webhook>[]>(
    () => [
      {
        id: "name",
        header: t("name"),
        cell: (webhook) => (
          <>
            <span className="block break-words">{webhook.name}</span>
            <span
              dir="ltr"
              className="text-app-ink-subtle block text-[13px] font-normal break-all"
            >
              {webhook.url}
            </span>
          </>
        ),
        sortValue: webhookName,
      },
      {
        id: "events",
        header: t("eventsColumn"),
        cell: (webhook) =>
          webhook.event_types.map(eventName).join(", ") || t("noEvents"),
      },
      {
        id: "status",
        header: t("status"),
        cell: (webhook) => t(`statuses.${webhook.status}`),
        sortValue: (webhook) => webhook.status,
      },
      {
        id: "secret",
        header: t("secretStartsWith"),
        cell: (webhook) => <span dir="ltr">{webhook.secret_prefix}…</span>,
        defaultHidden: true,
      },
      {
        id: "description",
        header: t("form.description"),
        cell: (webhook) => webhook.description ?? "-",
        defaultHidden: true,
      },
      {
        id: "updated",
        header: t("updated"),
        cell: (webhook) => <When value={webhook.updated_at} />,
        sortValue: (webhook) => webhook.updated_at,
      },
    ],
    [eventName, t],
  );

  if (!canList || isForbiddenError(webhooksQuery.error)) {
    return (
      <ForbiddenState
        title={t("title")}
        description={
          canList ? t("errors.forbidden") : t("errors.permissionRequired")
        }
        requestId={extractRequestIdFromError(webhooksQuery.error)}
        backHref="/admin"
      />
    );
  }

  function rowActions(webhook: Webhook): MenuAction[] {
    const log = {
      label: t("log.open"),
      onSelect: () => setPanel({ kind: "log", webhook }),
    };
    if (!canManage) return [log];
    return [
      log,
      {
        label: t("edit"),
        onSelect: () => setPanel({ kind: "form", webhook }),
      },
      ...(webhook.status === "active"
        ? [
            {
              label: t("test.send"),
              onSelect: () => testMutation.mutate(webhook),
            },
          ]
        : []),
      {
        label: t("rotate.action"),
        onSelect: () => {
          rotateMutation.reset();
          setPanel({ kind: "rotate", webhook });
        },
      },
      {
        label: t("delete.action"),
        danger: true,
        onSelect: () => {
          deleteMutation.reset();
          setPanel({ kind: "delete", webhook });
        },
      },
    ];
  }

  const delivery = testMutation.data?.items[0];
  return (
    <AdminPage
      page="webhooks"
      actions={
        canManage ? (
          <Button
            variant="primary"
            onClick={() => setPanel({ kind: "form", webhook: null })}
          >
            {t("add")}
          </Button>
        ) : undefined
      }
    >
      {testMutation.isError ? (
        <Notice tone="danger" onDismiss={() => testMutation.reset()}>
          {getApiErrorMessage(testMutation.error)}
        </Notice>
      ) : testMutation.isSuccess && delivery ? (
        <TestResult
          name={testMutation.variables.name}
          delivery={delivery}
          onDismiss={() => testMutation.reset()}
        />
      ) : null}
      <AdminTable
        label={t("title")}
        columns={columns}
        rows={webhooksQuery.data?.items ?? []}
        rowId={webhookId}
        rowLabel={webhookName}
        rowActions={rowActions}
        isLoading={webhooksQuery.isLoading}
        error={webhooksQuery.error}
        onRetry={() => void webhooksQuery.refetch()}
        emptyTitle={t("empty.title")}
        emptyDescription={t("empty.description")}
      />

      {panel?.kind === "form" ? (
        <WebhookForm
          webhook={panel.webhook}
          onClose={close}
          onSaved={(created) => {
            reload();
            close();
            if (created) setSecret(created.raw_secret);
          }}
        />
      ) : null}
      {panel?.kind === "log" ? (
        <DeliveryLog webhook={panel.webhook} onClose={close} />
      ) : null}
      {panel?.kind === "rotate" ? (
        <ConfirmDialog
          open
          title={t("rotate.title", { name: panel.webhook.name })}
          description={t("rotate.description")}
          confirmLabel={t("rotate.action")}
          pending={rotateMutation.isPending}
          error={
            rotateMutation.isError
              ? getApiErrorMessage(rotateMutation.error)
              : null
          }
          onConfirm={() => rotateMutation.mutate(panel.webhook.id)}
          onClose={close}
        />
      ) : null}
      {panel?.kind === "delete" ? (
        <ConfirmDialog
          open
          title={t("delete.title", { name: panel.webhook.name })}
          description={t("delete.description")}
          confirmLabel={t("delete.confirm")}
          typeToConfirm={panel.webhook.name}
          pending={deleteMutation.isPending}
          error={
            deleteMutation.isError
              ? getApiErrorMessage(deleteMutation.error)
              : null
          }
          onConfirm={() => deleteMutation.mutate(panel.webhook.id)}
          onClose={close}
        />
      ) : null}
      <SecretDialog
        title={t("secret.title")}
        label={t("secret.label")}
        secret={secret}
        onDone={() => {
          setSecret(null);
          rotateMutation.reset();
        }}
      >
        <p className="text-app-ink-muted">{t("secret.use")}</p>
      </SecretDialog>
    </AdminPage>
  );
}

function TestResult({
  name,
  delivery,
  onDismiss,
}: {
  name: string;
  delivery: WebhookDelivery;
  onDismiss: () => void;
}) {
  const t = useTranslations("adminWebhooks");
  const delivered = delivery.status === "delivered";
  const detail =
    (delivered ? null : delivery.error_message) ??
    (delivery.http_status_code === null
      ? null
      : `HTTP ${delivery.http_status_code}`);
  return (
    <Notice tone={delivered ? "success" : "danger"} onDismiss={onDismiss}>
      {t(delivered ? "test.delivered" : "test.failed", { name })}
      {detail ? ` ${detail}` : null}
    </Notice>
  );
}
