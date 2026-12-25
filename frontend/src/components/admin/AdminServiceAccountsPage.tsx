"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { useScopeName } from "@/components/admin/developers/scopes";
import { AdminPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import type { MenuAction } from "@/components/admin/kit/RowMenu";
import { When } from "@/components/admin/kit/When";
import { AccountForm } from "@/components/admin/service-accounts/AccountForm";
import { TokensPanel } from "@/components/admin/service-accounts/TokensPanel";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { TableColumn } from "@/components/ui/table/types";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  deactivateServiceAccount,
  listServiceAccounts,
  reactivateServiceAccount,
  type ServiceAccount,
} from "@/lib/api/service-accounts";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { usePermissions } from "@/lib/use-permissions";

const accountId = (account: ServiceAccount) => account.id;
const accountName = (account: ServiceAccount) => account.name;

type Panel =
  | { kind: "form"; account: ServiceAccount | null }
  | { kind: "tokens" | "deactivate"; account: ServiceAccount };

export function AdminServiceAccountsPage() {
  const t = useTranslations("adminServiceAccounts");
  const scopeName = useScopeName();
  const { hasPermission } = usePermissions();
  const canList = hasPermission("service_accounts:list");
  const canCreate = hasPermission("service_accounts:create");
  const canManage =
    hasPermission("service_accounts:manage") &&
    hasPermission("service_accounts:revoke");

  const [panel, setPanel] = useState<Panel | null>(null);
  const close = () => setPanel(null);
  const queryClient = useQueryClient();
  const accountsQuery = useQuery({
    queryKey: queryKeys.adminServiceAccounts.list,
    queryFn: listServiceAccounts,
    enabled: canList,
  });
  const reload = () => {
    void queryClient.invalidateQueries({
      queryKey: queryKeys.adminServiceAccounts.list,
    });
    close();
  };
  const deactivateMutation = useMutation({
    mutationFn: deactivateServiceAccount,
    onSuccess: reload,
  });
  const reactivateMutation = useMutation({
    mutationFn: reactivateServiceAccount,
    onSuccess: reload,
  });

  const columns = useMemo<TableColumn<ServiceAccount>[]>(
    () => [
      {
        id: "name",
        header: t("name"),
        cell: (account) => (
          <>
            <span className="block break-words">{account.name}</span>
            {account.description ? (
              <span className="text-app-ink-subtle block text-[13px] font-normal break-words">
                {account.description}
              </span>
            ) : null}
          </>
        ),
        sortValue: accountName,
      },
      {
        id: "environment",
        header: t("environment"),
        cell: (account) => t(`environments.${account.environment}`),
      },
      {
        id: "scopes",
        header: t("scopes"),
        cell: (account) =>
          account.scopes.map(scopeName).join(", ") || t("noScopes"),
      },
      {
        id: "used",
        header: t("lastUsed"),
        cell: (account) => (
          <When value={account.last_used_at} empty={t("neverUsed")} />
        ),
        sortValue: (account) => account.last_used_at,
      },
      {
        id: "status",
        header: t("status"),
        cell: (account) => t(account.is_active ? "active" : "inactive"),
        sortValue: (account) => Number(!account.is_active),
      },
    ],
    [scopeName, t],
  );

  if (!canList || isForbiddenError(accountsQuery.error)) {
    return (
      <ForbiddenState
        title={t("title")}
        description={
          canList ? t("errors.forbidden") : t("errors.permissionRequired")
        }
        requestId={extractRequestIdFromError(accountsQuery.error)}
        backHref="/admin"
      />
    );
  }

  function rowActions(account: ServiceAccount): MenuAction[] {
    const tokens = {
      label: t("tokens.title"),
      onSelect: () => setPanel({ kind: "tokens", account }),
    };
    if (!canManage) return [tokens];
    if (!account.is_active) {
      return [
        tokens,
        {
          label: t("reactivate"),
          onSelect: () => reactivateMutation.mutate(account.id),
        },
      ];
    }
    return [
      tokens,
      {
        label: t("edit"),
        onSelect: () => setPanel({ kind: "form", account }),
      },
      {
        label: t("deactivate"),
        danger: true,
        onSelect: () => {
          deactivateMutation.reset();
          setPanel({ kind: "deactivate", account });
        },
      },
    ];
  }

  return (
    <AdminPage
      page="serviceAccounts"
      actions={
        canCreate ? (
          <Button
            variant="primary"
            onClick={() => setPanel({ kind: "form", account: null })}
          >
            {t("create")}
          </Button>
        ) : undefined
      }
    >
      {reactivateMutation.isError ? (
        <Notice tone="danger" onDismiss={() => reactivateMutation.reset()}>
          {getApiErrorMessage(reactivateMutation.error)}
        </Notice>
      ) : null}
      <AdminTable
        label={t("title")}
        columns={columns}
        rows={accountsQuery.data?.items ?? []}
        rowId={accountId}
        rowLabel={accountName}
        rowActions={rowActions}
        onRowOpen={(account) => setPanel({ kind: "tokens", account })}
        isLoading={accountsQuery.isLoading}
        error={accountsQuery.error}
        onRetry={() => void accountsQuery.refetch()}
        emptyTitle={t("empty.title")}
        emptyDescription={t("empty.description")}
      />

      {panel?.kind === "form" ? (
        <AccountForm account={panel.account} onClose={close} onSaved={reload} />
      ) : null}
      {panel?.kind === "tokens" ? (
        <TokensPanel
          account={panel.account}
          canManage={canCreate && canManage}
          onClose={close}
        />
      ) : null}
      {panel?.kind === "deactivate" ? (
        <ConfirmDialog
          open
          title={t("deactivateDialog.title", { name: panel.account.name })}
          description={t("deactivateDialog.description")}
          confirmLabel={t("deactivate")}
          pending={deactivateMutation.isPending}
          error={
            deactivateMutation.isError
              ? getApiErrorMessage(deactivateMutation.error)
              : null
          }
          onConfirm={() => deactivateMutation.mutate(panel.account.id)}
          onClose={close}
        />
      ) : null}
    </AdminPage>
  );
}
