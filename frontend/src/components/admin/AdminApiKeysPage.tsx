"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ApiKeyForm } from "@/components/admin/developers/ApiKeyForm";
import { useScopeName } from "@/components/admin/developers/scopes";
import { AdminPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { SecretDialog } from "@/components/admin/kit/SecretDialog";
import { When } from "@/components/admin/kit/When";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlState } from "@/components/ui/use-url-state";
import {
  listApiKeys,
  revokeApiKey,
  rotateApiKey,
  type ApiKey,
} from "@/lib/api/api-keys";
import { getApiErrorMessage } from "@/lib/api/errors";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { usePermissions } from "@/lib/use-permissions";

const QUERY_API_KEYS = ["admin", "api_keys", "list"] as const;
const keyId = (key: ApiKey) => key.id;
const keyName = (key: ApiKey) => key.name;

type Task =
  | { kind: "form"; key: ApiKey | null }
  | { kind: "rotate" | "revoke"; key: ApiKey };

export function AdminApiKeysPage() {
  const t = useTranslations("adminApiKeys");
  const scopeName = useScopeName();
  const { hasPermission } = usePermissions();
  const canList = hasPermission("api_keys:list");
  const canManage =
    hasPermission("api_keys:create") && hasPermission("api_keys:revoke");

  // The list starts with the keys in use; "all" stands for no filter.
  const [status, setStatus] = useUrlState<string>("status", "active", [
    "active",
    "revoked",
    "all",
  ]);
  const [task, setTask] = useState<Task | null>(null);
  // Only while the dialog is open.
  const [secret, setSecret] = useState<string | null>(null);

  const queryClient = useQueryClient();
  const { runWithStepUp } = useStepUp();
  const keysQuery = useQuery({
    queryKey: QUERY_API_KEYS,
    queryFn: listApiKeys,
    enabled: canList,
  });
  const reload = () =>
    void queryClient.invalidateQueries({ queryKey: QUERY_API_KEYS });
  const confirmMutation = useMutation({
    mutationFn: async ({
      kind,
      key,
    }: Extract<Task, { kind: "rotate" | "revoke" }>) => {
      if (kind === "rotate") {
        return runWithStepUp(() => rotateApiKey(key.id));
      }
      await revokeApiKey(key.id);
      return null;
    },
    onSuccess: (created) => {
      reload();
      setTask(null);
      if (created) setSecret(created.raw_key);
    },
    // The answer holds the secret, so it must not stay in the cache.
    gcTime: 0,
  });

  const columns = useMemo<TableColumn<ApiKey>[]>(
    () => [
      {
        id: "name",
        header: t("form.name"),
        cell: (key) => (
          <>
            <span className="block break-words">{key.name}</span>
            {key.description ? (
              <span className="text-app-ink-subtle block text-[13px] font-normal break-words">
                {key.description}
              </span>
            ) : null}
          </>
        ),
        sortValue: keyName,
      },
      {
        id: "prefix",
        header: t("startsWith"),
        cell: (key) => <span dir="ltr">{key.key_prefix}…</span>,
      },
      {
        id: "scopes",
        header: t("scopes"),
        cell: (key) => key.scopes.map(scopeName).join(", ") || t("noScopes"),
      },
      {
        id: "used",
        header: t("lastUsed"),
        cell: (key) => <When value={key.last_used_at} empty={t("neverUsed")} />,
        sortValue: (key) => key.last_used_at,
      },
      {
        id: "status",
        header: t("status"),
        cell: (key) => (
          <>
            <span className="block">{t(`statuses.${key.status}`)}</span>
            {key.expires_at ? (
              <span className="text-app-ink-subtle block text-[13px]">
                {t("expires")} <When value={key.expires_at} />
              </span>
            ) : null}
          </>
        ),
      },
    ],
    [scopeName, t],
  );

  if (!canList || isForbiddenError(keysQuery.error)) {
    return (
      <ForbiddenState
        title={t("title")}
        description={
          canList ? t("errors.forbidden") : t("errors.permissionRequired")
        }
        requestId={extractRequestIdFromError(keysQuery.error)}
        backHref="/admin"
      />
    );
  }

  const keys = keysQuery.data?.items ?? [];
  const create = canManage ? (
    <Button
      variant="primary"
      onClick={() => setTask({ kind: "form", key: null })}
    >
      {t("createKey")}
    </Button>
  ) : undefined;
  const ask = (kind: "rotate" | "revoke", key: ApiKey) => () => {
    confirmMutation.reset();
    setTask({ kind, key });
  };
  return (
    <AdminPage page="apiKeys" actions={create}>
      <AdminTable
        label={t("title")}
        columns={columns}
        rows={keys.filter((key) => status === "all" || key.status === status)}
        rowId={keyId}
        rowLabel={keyName}
        rowActions={
          canManage
            ? (key) =>
                key.status === "active"
                  ? [
                      {
                        label: t("edit"),
                        onSelect: () => setTask({ kind: "form", key }),
                      },
                      { label: t("rotate"), onSelect: ask("rotate", key) },
                      {
                        label: t("revoke"),
                        danger: true,
                        onSelect: ask("revoke", key),
                      },
                    ]
                  : []
            : undefined
        }
        filters={
          keys.some((key) => key.status === "revoked")
            ? [
                {
                  id: "status",
                  label: t("status"),
                  value: status === "all" ? null : status,
                  initial: "active",
                  onChange: (value) => setStatus(value ?? "all"),
                  options: (["active", "revoked"] as const).map((value) => ({
                    value,
                    label: t(`statuses.${value}`),
                  })),
                },
              ]
            : undefined
        }
        isLoading={keysQuery.isLoading}
        error={keysQuery.error}
        onRetry={() => void keysQuery.refetch()}
        emptyTitle={t("empty.title")}
        emptyDescription={t("empty.description")}
      />

      {task?.kind === "form" ? (
        <ApiKeyForm
          apiKey={task.key}
          onClose={() => setTask(null)}
          onSaved={(created) => {
            reload();
            setTask(null);
            if (created) setSecret(created.raw_key);
          }}
        />
      ) : null}
      {task && task.kind !== "form" ? (
        <ConfirmDialog
          open
          title={t(`${task.kind}Dialog.title`, { name: task.key.name })}
          description={t(`${task.kind}Dialog.description`)}
          confirmLabel={t(task.kind === "rotate" ? "rotateKey" : "revokeKey")}
          pending={confirmMutation.isPending}
          error={
            confirmMutation.isError &&
            !isStepUpCancelledError(confirmMutation.error)
              ? getApiErrorMessage(confirmMutation.error)
              : null
          }
          onConfirm={() => confirmMutation.mutate(task)}
          onClose={() => setTask(null)}
        />
      ) : null}
      <SecretDialog
        title={t("created.title")}
        label={t("created.label")}
        secret={secret}
        onDone={() => {
          setSecret(null);
          confirmMutation.reset();
        }}
      />
    </AdminPage>
  );
}
