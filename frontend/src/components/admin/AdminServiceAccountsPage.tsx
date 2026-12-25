"use client";

import { Button } from "@/components/ui/Button";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import {
  deactivateServiceAccount,
  listServiceAccounts,
  reactivateServiceAccount,
  type ServiceAccount,
  type ServiceAccountTokenCreated,
} from "@/lib/api/service-accounts";
import { getApiErrorMessage } from "@/lib/api/errors";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { usePermissions } from "@/lib/use-permissions";
import { type PanelState } from "@/components/admin/service-accounts/svcShared";
import { CreatedTokenBanner } from "@/components/admin/service-accounts/CreatedTokenBanner";
import { AccountFormPanel } from "@/components/admin/service-accounts/AccountFormPanel";
import { TokenFormPanel } from "@/components/admin/service-accounts/TokenFormPanel";
import { TokensPanel } from "@/components/admin/service-accounts/TokensPanel";
import { ServiceAccountCard } from "@/components/admin/service-accounts/AccountCards";
import { queryKeys } from "@/lib/api/query";

export function AdminServiceAccountsPage() {
  const { hasPermission } = usePermissions();
  const canList = hasPermission("service_accounts:list");
  const canCreate = hasPermission("service_accounts:create");
  const canManage =
    hasPermission("service_accounts:manage") &&
    hasPermission("service_accounts:revoke");

  const [panel, setPanel] = useState<PanelState>({ kind: "idle" });
  const [deactivateTarget, setDeactivateTarget] =
    useState<ServiceAccount | null>(null);
  const [deactivateError, setDeactivateError] = useState<string | null>(null);
  const [newToken, setNewToken] = useState<ServiceAccountTokenCreated | null>(
    null,
  );

  const queryClient = useQueryClient();

  const accountsQuery = useQuery({
    queryKey: queryKeys.adminServiceAccounts.list,
    queryFn: listServiceAccounts,
    enabled: canList,
  });

  const deactivateMutation = useMutation({
    mutationFn: (accountId: string) => deactivateServiceAccount(accountId),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: queryKeys.adminServiceAccounts.list,
      });
      setDeactivateTarget(null);
      setDeactivateError(null);
    },
    onError: (err) => setDeactivateError(getApiErrorMessage(err)),
  });

  const reactivateMutation = useMutation({
    mutationFn: (accountId: string) => reactivateServiceAccount(accountId),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: queryKeys.adminServiceAccounts.list,
      });
    },
  });

  if (!canList) {
    return (
      <ForbiddenState
        title="Service Accounts"
        description="You need the service_accounts:list permission to access this page."
        backHref="/dashboard"
      />
    );
  }

  if (accountsQuery.isLoading) return <LoadingState />;

  if (accountsQuery.isError) {
    if (isForbiddenError(accountsQuery.error)) {
      return (
        <ForbiddenState
          title="Service Accounts"
          description="You do not have access to service account management."
          requestId={extractRequestIdFromError(accountsQuery.error)}
          backHref="/dashboard"
        />
      );
    }
    return <ErrorState description={getApiErrorMessage(accountsQuery.error)} />;
  }

  // A card only offers the actions that fit its state, so both lists share these.
  const cardActions = {
    onEdit: (account: ServiceAccount) =>
      setPanel({ kind: "edit_account", account }),
    onViewTokens: (account: ServiceAccount) =>
      setPanel({ kind: "view_tokens", account }),
    onDeactivate: (account: ServiceAccount) => {
      setDeactivateTarget(account);
      setDeactivateError(null);
    },
    onReactivate: (account: ServiceAccount) =>
      reactivateMutation.mutate(account.id),
  };

  const accounts = accountsQuery.data?.items ?? [];
  const activeAccounts = accounts.filter((a) => a.is_active);
  const inactiveAccounts = accounts.filter((a) => !a.is_active);

  return (
    <div className="mx-auto max-w-4xl space-y-8 px-4 py-8">
      <div className="flex items-start justify-between">
        <div>
          <p className="text-app-ink-muted mb-1 text-[13px] font-semibold">
            Admin
          </p>
          <h1 className="text-app-ink text-2xl font-semibold">
            Service Accounts
          </h1>
          <p className="text-app-ink-muted mt-1 text-sm">
            Machine identities for CI pipelines, connectors, and automation.
            Tokens are scoped, shown once, and stored hashed.
          </p>
        </div>
        {canCreate && (
          <Button
            onClick={() => setPanel({ kind: "create_account" })}
            variant="primary"
          >
            + Create service account
          </Button>
        )}
      </div>

      {reactivateMutation.isError && (
        <p
          role="alert"
          className="bg-app-danger-soft text-app-danger rounded-lg px-3 py-2 text-sm"
        >
          {getApiErrorMessage(reactivateMutation.error)}
        </p>
      )}

      <section>
        <h2 className="text-app-ink mb-4 text-base font-semibold">
          Active accounts
          <span className="text-app-ink-muted ms-2 text-sm font-normal">
            ({activeAccounts.length})
          </span>
        </h2>
        {activeAccounts.length === 0 ? (
          <div className="border-app-border text-app-ink-muted rounded-lg border border-dashed p-8 text-center text-sm">
            No active service accounts.
            {canCreate && (
              <>
                {" "}
                <button
                  type="button"
                  onClick={() => setPanel({ kind: "create_account" })}
                  className="app-focus text-app-accent rounded font-medium hover:underline"
                >
                  Create one
                </button>{" "}
                to enable non-human API access.
              </>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            {activeAccounts.map((account) => (
              <ServiceAccountCard
                key={account.id}
                account={account}
                canManage={canManage}
                {...cardActions}
              />
            ))}
          </div>
        )}
      </section>

      {inactiveAccounts.length > 0 && (
        <section>
          <h2 className="text-app-ink mb-4 text-base font-semibold">
            Inactive accounts
            <span className="text-app-ink-muted ms-2 text-sm font-normal">
              ({inactiveAccounts.length})
            </span>
          </h2>
          <div className="space-y-3">
            {inactiveAccounts.map((account) => (
              <ServiceAccountCard
                key={account.id}
                account={account}
                canManage={canManage}
                {...cardActions}
              />
            ))}
          </div>
        </section>
      )}

      {/* Deactivate confirmation dialog */}
      {deactivateTarget && (
        <div
          className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center"
          role="dialog"
          aria-modal="true"
          aria-labelledby="deactivate-dialog-title"
        >
          <div className="bg-app-surface w-full max-w-sm rounded-lg p-6">
            <h3
              id="deactivate-dialog-title"
              className="text-app-ink mb-2 text-base font-semibold"
            >
              Deactivate &ldquo;{deactivateTarget.name}&rdquo;?
            </h3>
            <p className="text-app-ink-muted mb-4 text-sm">
              All tokens for this service account will stop working immediately.
              You can reactivate later.
            </p>
            {deactivateError && (
              <p className="bg-app-danger-soft text-app-danger mb-3 rounded-lg px-3 py-2 text-sm">
                {deactivateError}
              </p>
            )}
            <div className="flex gap-3">
              <Button
                onClick={() => deactivateMutation.mutate(deactivateTarget.id)}
                disabled={deactivateMutation.isPending}
                variant="danger"
              >
                {deactivateMutation.isPending ? "Deactivating…" : "Deactivate"}
              </Button>
              <Button
                onClick={() => {
                  setDeactivateTarget(null);
                  setDeactivateError(null);
                }}
                disabled={deactivateMutation.isPending}
              >
                Cancel
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* Create account panel */}
      {panel.kind === "create_account" && (
        <AccountFormPanel
          mode="create"
          onClose={() => setPanel({ kind: "idle" })}
          onSaved={() => setPanel({ kind: "idle" })}
        />
      )}

      {/* Edit account panel */}
      {panel.kind === "edit_account" && (
        <AccountFormPanel
          mode="edit"
          existing={panel.account}
          onClose={() => setPanel({ kind: "idle" })}
          onSaved={() => setPanel({ kind: "idle" })}
        />
      )}

      {/* Tokens panel */}
      {panel.kind === "view_tokens" && (
        <TokensPanel
          account={panel.account}
          canManage={canCreate && canManage}
          onClose={() => setPanel({ kind: "idle" })}
          onIssue={() =>
            setPanel({ kind: "create_token", account: panel.account })
          }
          onNewToken={(result) => {
            setNewToken(result);
          }}
        />
      )}

      {/* Issue token panel */}
      {panel.kind === "create_token" && (
        <TokenFormPanel
          account={panel.account}
          onClose={() =>
            setPanel({ kind: "view_tokens", account: panel.account })
          }
          onCreated={(result) => {
            setPanel({ kind: "view_tokens", account: panel.account });
            setNewToken(result);
          }}
        />
      )}

      {/* Raw token shown once */}
      {newToken && (
        <CreatedTokenBanner
          result={newToken}
          onClose={() => setNewToken(null)}
        />
      )}
    </div>
  );
}
