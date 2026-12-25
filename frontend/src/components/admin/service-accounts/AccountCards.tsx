"use client";

import {
  type ServiceAccount,
  type ServiceAccountToken,
} from "@/lib/api/service-accounts";
import { ENV_LABELS } from "@/components/admin/service-accounts/svcShared";

export function TokenCard({
  token,
  canManage,
  onRevoke,
  onRotate,
}: {
  token: ServiceAccountToken;
  canManage: boolean;
  /** Only used when the token can be managed. */
  onRevoke?: () => void;
  onRotate?: () => void;
}) {
  const isRevoked = token.status === "revoked";
  return (
    <div
      className={`rounded-lg border p-4 ${
        isRevoked
          ? "border-app-border bg-app-surface opacity-60"
          : "border-app-border bg-app-surface"
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-app-ink font-medium">{token.name}</span>
            {isRevoked ? (
              <span className="text-app-danger text-[13px] font-medium">
                Revoked
              </span>
            ) : (
              <span className="text-app-ink-muted text-[13px] font-medium">
                Active
              </span>
            )}
          </div>
          <div className="text-app-ink-muted mt-1 flex flex-wrap gap-3 text-[13px]">
            <span>
              Prefix:{" "}
              <code className="text-app-ink font-mono">
                {token.token_prefix}…
              </code>
            </span>
            {token.last_used_at ? (
              <span>
                Last used:{" "}
                {new Date(token.last_used_at).toLocaleDateString(undefined, {
                  month: "short",
                  day: "numeric",
                  year: "numeric",
                })}
              </span>
            ) : (
              <span>Never used</span>
            )}
          </div>
        </div>
        {canManage && !isRevoked && (
          <div className="flex shrink-0 gap-3">
            <button
              type="button"
              onClick={onRotate}
              className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
            >
              Rotate
            </button>
            <button
              type="button"
              onClick={onRevoke}
              className="app-focus text-app-danger rounded text-sm font-medium hover:underline"
            >
              Revoke
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

export function ServiceAccountCard({
  account,
  canManage,
  onEdit,
  onViewTokens,
  onDeactivate,
  onReactivate,
}: {
  account: ServiceAccount;
  canManage: boolean;
  onEdit: (account: ServiceAccount) => void;
  onViewTokens: (account: ServiceAccount) => void;
  onDeactivate: (account: ServiceAccount) => void;
  onReactivate: (account: ServiceAccount) => void;
}) {
  return (
    <div
      className={`rounded-lg border p-5 ${
        !account.is_active
          ? "border-app-border bg-app-surface opacity-60"
          : "border-app-border bg-app-surface"
      }`}
    >
      <div className="mb-2 flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-app-ink font-semibold">{account.name}</span>
            {account.is_active ? (
              <span className="text-app-ink-muted text-[13px] font-medium">
                Active
              </span>
            ) : (
              <span className="text-app-ink-muted text-[13px] font-medium">
                Inactive
              </span>
            )}
            <span className="text-app-ink-muted text-[13px]">
              {ENV_LABELS[account.environment] ?? account.environment}
            </span>
          </div>
          {account.description && (
            <p className="text-app-ink-muted mt-0.5 text-sm">
              {account.description}
            </p>
          )}
        </div>
      </div>

      {account.scopes.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-1">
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

      <div className="text-app-ink-muted mb-3 flex flex-wrap gap-3 text-[13px]">
        {account.last_used_at ? (
          <span>
            Last used:{" "}
            {new Date(account.last_used_at).toLocaleDateString(undefined, {
              month: "short",
              day: "numeric",
              year: "numeric",
            })}
          </span>
        ) : (
          <span>Never used</span>
        )}
      </div>

      <div className="flex gap-3">
        <button
          type="button"
          onClick={() => onViewTokens(account)}
          className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
        >
          Tokens
        </button>
        {canManage && account.is_active && (
          <>
            <button
              type="button"
              onClick={() => onEdit(account)}
              className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
            >
              Edit
            </button>
            <button
              type="button"
              onClick={() => onDeactivate(account)}
              className="app-focus text-app-danger rounded text-sm font-medium hover:underline"
            >
              Deactivate
            </button>
          </>
        )}
        {canManage && !account.is_active && (
          <button
            type="button"
            onClick={() => onReactivate(account)}
            className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
          >
            Reactivate
          </button>
        )}
      </div>
    </div>
  );
}
