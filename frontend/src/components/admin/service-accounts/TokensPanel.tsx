"use client";

import { Button } from "@/components/ui/Button";
import { useState } from "react";
import { useStepUp } from "@/lib/auth/use-step-up";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  listTokens,
  revokeToken,
  rotateToken,
  type ServiceAccount,
  type ServiceAccountToken,
  type ServiceAccountTokenCreated,
} from "@/lib/api/service-accounts";
import { getApiErrorMessage } from "@/lib/api/errors";
import { ENV_LABELS } from "@/components/admin/service-accounts/svcShared";
import { TokenCard } from "@/components/admin/service-accounts/AccountCards";
import { queryKeys } from "@/lib/api/query";

export function TokensPanel({
  account,
  canManage,
  onClose,
  onIssue,
  onNewToken,
}: {
  account: ServiceAccount;
  canManage: boolean;
  onClose: () => void;
  onIssue: () => void;
  onNewToken: (result: ServiceAccountTokenCreated) => void;
}) {
  const [revokeTarget, setRevokeTarget] = useState<ServiceAccountToken | null>(
    null,
  );
  const [revokeError, setRevokeError] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const { runWithStepUp } = useStepUp();

  const tokensQuery = useQuery({
    queryKey: queryKeys.adminServiceAccounts.tokens(account.id),
    queryFn: () => listTokens(account.id),
  });

  const revokeMutation = useMutation({
    mutationFn: (tokenId: string) => revokeToken(account.id, tokenId),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: queryKeys.adminServiceAccounts.tokens(account.id),
      });
      setRevokeTarget(null);
      setRevokeError(null);
    },
    onError: (err) => setRevokeError(getApiErrorMessage(err)),
  });

  const rotateMutation = useMutation({
    mutationFn: (tokenId: string) =>
      runWithStepUp(() => rotateToken(account.id, tokenId)),
    onSuccess: (result) => {
      queryClient.invalidateQueries({
        queryKey: queryKeys.adminServiceAccounts.tokens(account.id),
      });
      onNewToken(result);
    },
    onError: () => {},
  });

  const tokens = tokensQuery.data?.items ?? [];
  const activeTokens = tokens.filter((t) => t.status === "active");
  const revokedTokens = tokens.filter((t) => t.status === "revoked");

  return (
    <>
      <aside className="border-app-border bg-app-surface fixed inset-y-0 end-0 z-40 flex w-full max-w-lg flex-col border-s shadow-xl">
        <div className="border-app-border flex items-center justify-between border-b px-6 py-4">
          <div>
            <h2 className="text-app-ink text-lg font-semibold">
              {account.name}
            </h2>
            <span className="text-app-ink-muted text-sm">
              {ENV_LABELS[account.environment] ?? account.environment} •{" "}
              {account.is_active ? "Active" : "Inactive"}
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="app-focus text-app-ink-muted hover:text-app-ink rounded"
            aria-label="Close"
          >
            ✕
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-6 py-5">
          {account.scopes.length > 0 && (
            <div className="mb-5 flex flex-wrap gap-1">
              {account.scopes.map((s) => (
                <span
                  key={s}
                  className="bg-app-subtle text-app-ink rounded px-2 py-0.5 text-[13px]"
                >
                  {s}
                </span>
              ))}
            </div>
          )}

          <div className="mb-4 flex items-center justify-between">
            <h3 className="text-app-ink text-sm font-semibold">
              Tokens
              {activeTokens.length > 0 && (
                <span className="text-app-ink-muted ms-1 font-normal">
                  ({activeTokens.length} active)
                </span>
              )}
            </h3>
            {canManage && account.is_active && (
              <Button onClick={onIssue} variant="primary" size="sm">
                + Issue token
              </Button>
            )}
          </div>

          {tokensQuery.isLoading ? (
            <div className="text-app-ink-muted py-4 text-center text-sm">
              Loading tokens…
            </div>
          ) : activeTokens.length === 0 && revokedTokens.length === 0 ? (
            <div className="border-app-border text-app-ink-muted rounded-lg border border-dashed p-6 text-center text-sm">
              No tokens yet.
              {canManage && account.is_active && (
                <>
                  {" "}
                  <button
                    type="button"
                    onClick={onIssue}
                    className="app-focus text-app-accent rounded font-medium hover:underline"
                  >
                    Issue one
                  </button>{" "}
                  to start making authenticated requests.
                </>
              )}
            </div>
          ) : (
            <div className="space-y-3">
              {activeTokens.map((token) => (
                <TokenCard
                  key={token.id}
                  token={token}
                  canManage={canManage}
                  onRevoke={() => {
                    setRevokeTarget(token);
                    setRevokeError(null);
                  }}
                  onRotate={() => rotateMutation.mutate(token.id)}
                />
              ))}
              {revokedTokens.length > 0 && (
                <div className="mt-4">
                  <p className="text-app-ink-muted mb-2 text-[13px] font-semibold">
                    Revoked ({revokedTokens.length})
                  </p>
                  {revokedTokens.map((token) => (
                    <TokenCard key={token.id} token={token} canManage={false} />
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </aside>

      {revokeTarget && (
        <div
          className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center"
          role="dialog"
          aria-modal="true"
          aria-labelledby="revoke-token-title"
        >
          <div className="bg-app-surface w-full max-w-sm rounded-lg p-6">
            <h3
              id="revoke-token-title"
              className="text-app-ink mb-2 text-base font-semibold"
            >
              Revoke &ldquo;{revokeTarget.name}&rdquo;?
            </h3>
            <p className="text-app-ink-muted mb-4 text-sm">
              The token will stop working immediately. This cannot be undone.
            </p>
            {revokeError && (
              <p className="bg-app-danger-soft text-app-danger mb-3 rounded-lg px-3 py-2 text-sm">
                {revokeError}
              </p>
            )}
            <div className="flex gap-3">
              <Button
                onClick={() => revokeMutation.mutate(revokeTarget.id)}
                disabled={revokeMutation.isPending}
                variant="danger"
              >
                {revokeMutation.isPending ? "Revoking…" : "Revoke token"}
              </Button>
              <Button
                onClick={() => {
                  setRevokeTarget(null);
                  setRevokeError(null);
                }}
                disabled={revokeMutation.isPending}
              >
                Cancel
              </Button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
