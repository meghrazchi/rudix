"use client";

import { Input, Textarea } from "@/components/ui/Input";
import { Button } from "@/components/ui/Button";
import { useState, type FormEvent } from "react";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";

import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import {
  createApiKey,
  listApiKeys,
  revokeApiKey,
  rotateApiKey,
  updateApiKey,
  VALID_SCOPES,
  type ApiKey,
  type ApiKeyCreated,
} from "@/lib/api/api-keys";
import { getApiErrorMessage } from "@/lib/api/errors";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { usePermissions } from "@/lib/use-permissions";

const QUERY_API_KEYS = ["admin", "api_keys", "list"] as const;

const SCOPE_KEYS: Record<string, string> = {
  "documents:read": "documentsRead",
  "documents:write": "documentsWrite",
  "collections:read": "collectionsRead",
  "collections:write": "collectionsWrite",
  "chat:write": "chatWrite",
  "evaluations:run": "evaluationsRun",
  "evaluations:manage": "evaluationsManage",
  "quality_gates:run": "qualityGatesRun",
  "webhooks:manage": "webhooksManage",
  "connectors:manage": "connectorsManage",
};

type PanelState =
  | { kind: "idle" }
  | { kind: "create" }
  | { kind: "edit"; key: ApiKey }
  | { kind: "created"; result: ApiKeyCreated };

function CopyButton({ value }: { value: string }) {
  const t = useTranslations("adminApiKeys");
  const [copied, setCopied] = useState(false);
  return (
    <Button
      onClick={async () => {
        await navigator.clipboard.writeText(value);
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      }}
      variant="primary"
      size="sm"
    >
      {copied ? t("copied") : t("copyKey")}
    </Button>
  );
}

function CreatedKeyBanner({
  result,
  onClose,
}: {
  result: ApiKeyCreated;
  onClose: () => void;
}) {
  const t = useTranslations("adminApiKeys");
  return (
    <div
      className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center"
      role="dialog"
      aria-modal="true"
      aria-labelledby="created-key-title"
    >
      <div className="bg-app-surface w-full max-w-lg rounded-lg p-6">
        <h3
          id="created-key-title"
          className="text-app-ink mb-1 text-base font-semibold"
        >
          {t("created.title")}
        </h3>
        <p className="text-app-ink-muted mb-4 text-sm">
          {t("created.description")}
        </p>
        <div className="border-app-border bg-app-surface mb-4 flex items-center gap-2 rounded-lg border px-3 py-2">
          <code className="text-app-ink flex-1 font-mono text-sm break-all">
            {result.raw_key}
          </code>
          <CopyButton value={result.raw_key} />
        </div>
        <div className="text-app-ink-muted mb-4 text-sm">
          <span className="text-app-ink font-medium">{t("prefix")}:</span>{" "}
          <code className="font-mono">{result.key_prefix}</code>
          {result.scopes.length > 0 && (
            <>
              <span className="text-app-ink ms-4 font-medium">
                {t("scopes")}:
              </span>{" "}
              {result.scopes.join(", ")}
            </>
          )}
        </div>
        <Button onClick={onClose} variant="primary">
          {t("done")}
        </Button>
      </div>
    </div>
  );
}

function ApiKeyFormPanel({
  mode,
  existingKey,
  onClose,
  onSaved,
}: {
  mode: "create" | "edit";
  existingKey?: ApiKey;
  onClose: () => void;
  onSaved: (result?: ApiKeyCreated) => void;
}) {
  const t = useTranslations("adminApiKeys");
  const [name, setName] = useState(existingKey?.name ?? "");
  const [description, setDescription] = useState(
    existingKey?.description ?? "",
  );
  const [selectedScopes, setSelectedScopes] = useState<Set<string>>(
    new Set(existingKey?.scopes ?? []),
  );
  const [error, setError] = useState<string | null>(null);

  const queryClient = useQueryClient();
  const { runWithStepUp } = useStepUp();

  const createMutation = useMutation({
    mutationFn: () =>
      runWithStepUp(() =>
        createApiKey({
          name: name.trim(),
          description: description.trim() || null,
          scopes: Array.from(selectedScopes),
        }),
      ),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: QUERY_API_KEYS });
      onSaved(result);
    },
    onError: (err) =>
      isStepUpCancelledError(err)
        ? undefined
        : setError(getApiErrorMessage(err)),
  });

  const updateMutation = useMutation({
    mutationFn: () =>
      updateApiKey(existingKey!.id, {
        name: name.trim(),
        description: description.trim() || null,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_API_KEYS });
      onSaved();
    },
    onError: (err) => setError(getApiErrorMessage(err)),
  });

  const isPending = createMutation.isPending || updateMutation.isPending;

  function toggleScope(scope: string, checked: boolean) {
    setSelectedScopes((prev) => {
      const next = new Set(prev);
      if (checked) next.add(scope);
      else next.delete(scope);
      return next;
    });
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (mode === "create") createMutation.mutate();
    else updateMutation.mutate();
  }

  return (
    <aside className="border-app-border bg-app-surface fixed inset-y-0 end-0 z-40 flex w-full max-w-md flex-col border-s shadow-xl">
      <div className="border-app-border flex items-center justify-between border-b px-6 py-4">
        <h2 className="text-app-ink text-lg font-semibold">
          {mode === "create" ? t("form.createTitle") : t("form.editTitle")}
        </h2>
        <button
          type="button"
          onClick={onClose}
          className="app-focus text-app-ink-muted hover:text-app-ink rounded"
          aria-label={t("close")}
        >
          ✕
        </button>
      </div>

      <form
        onSubmit={handleSubmit}
        className="flex flex-1 flex-col overflow-y-auto"
      >
        <div className="flex-1 space-y-5 px-6 py-5">
          <div>
            <label className="text-app-ink mb-1 block text-sm font-medium">
              {t("form.name")} <span className="text-app-danger">*</span>
            </label>
            <Input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={256}
              required
              placeholder={t("form.namePlaceholder")}
            />
          </div>

          <div>
            <label className="text-app-ink mb-1 block text-sm font-medium">
              {t("form.description")}
            </label>
            <Textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
              maxLength={1024}
              className="resize-none"
              placeholder={t("form.descriptionPlaceholder")}
            />
          </div>

          {mode === "create" && (
            <div>
              <p className="text-app-ink mb-2 text-sm font-medium">
                {t("scopes")}
              </p>
              <div className="bg-app-surface space-y-2 rounded-lg p-3">
                {VALID_SCOPES.map((scope) => (
                  <label
                    key={scope}
                    className="flex cursor-pointer items-center gap-2"
                  >
                    <input
                      type="checkbox"
                      className="app-focus accent-app-accent h-4 w-4 shrink-0"
                      checked={selectedScopes.has(scope)}
                      onChange={(e) => toggleScope(scope, e.target.checked)}
                    />
                    <span className="text-app-ink text-sm">
                      {SCOPE_KEYS[scope]
                        ? t(`scopeLabels.${SCOPE_KEYS[scope]}`)
                        : scope}
                    </span>
                  </label>
                ))}
              </div>
              <p className="text-app-ink-muted mt-1 text-[13px]">
                {t("form.scopesHint")}
              </p>
            </div>
          )}
        </div>

        {error && (
          <p className="bg-app-danger-soft text-app-danger mx-6 mb-3 rounded-lg px-3 py-2 text-sm">
            {error}
          </p>
        )}

        <div className="border-app-border flex gap-3 border-t px-6 py-4">
          <Button
            type="submit"
            disabled={isPending || !name.trim()}
            variant="primary"
          >
            {isPending
              ? t("saving")
              : mode === "create"
                ? t("createKey")
                : t("saveChanges")}
          </Button>
          <Button onClick={onClose} disabled={isPending}>
            {t("cancel")}
          </Button>
        </div>
      </form>
    </aside>
  );
}

function ApiKeyCard({
  apiKey,
  canManage,
  onEdit,
  onRevoke,
  onRotate,
}: {
  apiKey: ApiKey;
  canManage: boolean;
  // Revoked keys render no actions, so their cards pass no handlers.
  onEdit?: (key: ApiKey) => void;
  onRevoke?: (key: ApiKey) => void;
  onRotate?: (key: ApiKey) => void;
}) {
  const t = useTranslations("adminApiKeys");
  const locale = useLocale();
  const isRevoked = apiKey.status === "revoked";

  return (
    <div
      className={`rounded-lg border p-5 ${
        isRevoked
          ? "border-app-border bg-app-surface opacity-60"
          : "border-app-border bg-app-surface"
      }`}
    >
      <div className="mb-2 flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-app-ink font-semibold">{apiKey.name}</span>
            {isRevoked ? (
              <span className="text-app-danger text-[13px] font-medium">
                {t("statuses.revoked")}
              </span>
            ) : (
              <span className="text-app-ink-muted text-[13px] font-medium">
                {t("statuses.active")}
              </span>
            )}
          </div>
          {apiKey.description && (
            <p className="text-app-ink-muted mt-0.5 text-sm">
              {apiKey.description}
            </p>
          )}
        </div>
      </div>

      <div className="text-app-ink-muted mb-3 flex flex-wrap items-center gap-3 text-[13px]">
        <span>
          {t("prefix")}:{" "}
          <code className="text-app-ink font-mono">{apiKey.key_prefix}…</code>
        </span>
        {apiKey.last_used_at ? (
          <span>
            {t("lastUsed")}:{" "}
            {new Date(apiKey.last_used_at).toLocaleDateString(locale, {
              month: "short",
              day: "numeric",
              year: "numeric",
            })}
          </span>
        ) : (
          <span>{t("neverUsed")}</span>
        )}
        {apiKey.expires_at && (
          <span>
            {t("expires")}:{" "}
            {new Date(apiKey.expires_at).toLocaleDateString(locale, {
              month: "short",
              day: "numeric",
              year: "numeric",
            })}
          </span>
        )}
      </div>

      {apiKey.scopes.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-1">
          {apiKey.scopes.map((s) => (
            <span
              key={s}
              className="bg-app-subtle text-app-ink rounded px-2 py-0.5 text-[13px]"
            >
              {s}
            </span>
          ))}
        </div>
      )}

      {canManage && !isRevoked && (
        <div className="flex gap-3">
          <button
            type="button"
            onClick={() => onEdit?.(apiKey)}
            className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
          >
            {t("edit")}
          </button>
          <button
            type="button"
            onClick={() => onRotate?.(apiKey)}
            className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
          >
            {t("rotate")}
          </button>
          <button
            type="button"
            onClick={() => onRevoke?.(apiKey)}
            className="app-focus text-app-danger rounded text-sm font-medium hover:underline"
          >
            {t("revoke")}
          </button>
        </div>
      )}
    </div>
  );
}

export function AdminApiKeysPage() {
  const t = useTranslations("adminApiKeys");
  const { hasPermission } = usePermissions();
  const canList = hasPermission("api_keys:list");
  const canManage =
    hasPermission("api_keys:create") && hasPermission("api_keys:revoke");

  const [panel, setPanel] = useState<PanelState>({ kind: "idle" });
  const [revokeTarget, setRevokeTarget] = useState<ApiKey | null>(null);
  const [revokeError, setRevokeError] = useState<string | null>(null);
  const [rotateResult, setRotateResult] = useState<ApiKeyCreated | null>(null);

  const queryClient = useQueryClient();
  const { runWithStepUp } = useStepUp();

  const keysQuery = useQuery({
    queryKey: QUERY_API_KEYS,
    queryFn: listApiKeys,
    enabled: canList,
  });

  const revokeMutation = useMutation({
    mutationFn: (keyId: string) => revokeApiKey(keyId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_API_KEYS });
      setRevokeTarget(null);
      setRevokeError(null);
    },
    onError: (err) =>
      isStepUpCancelledError(err)
        ? undefined
        : setRevokeError(getApiErrorMessage(err)),
  });

  const rotateMutation = useMutation({
    mutationFn: (keyId: string) => runWithStepUp(() => rotateApiKey(keyId)),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: QUERY_API_KEYS });
      setRotateResult(result);
    },
    onError: (err) => setRevokeError(getApiErrorMessage(err)),
  });

  if (!canList) {
    return (
      <ForbiddenState
        title={t("title")}
        description={t("errors.permissionRequired")}
        backHref="/dashboard"
      />
    );
  }

  if (keysQuery.isLoading) return <LoadingState title={t("loading")} />;

  if (keysQuery.isError) {
    if (isForbiddenError(keysQuery.error)) {
      return (
        <ForbiddenState
          title={t("title")}
          description={t("errors.forbidden")}
          requestId={extractRequestIdFromError(keysQuery.error)}
          backHref="/dashboard"
        />
      );
    }
    return <ErrorState description={getApiErrorMessage(keysQuery.error)} />;
  }

  const keys = keysQuery.data?.items ?? [];
  const activeKeys = keys.filter((k) => k.status === "active");
  const revokedKeys = keys.filter((k) => k.status === "revoked");

  return (
    <div className="mx-auto max-w-4xl space-y-8 px-4 py-8">
      <div className="flex items-start justify-between">
        <div>
          <p className="text-app-ink-muted mb-1 text-[13px] font-semibold">
            {t("admin")}
          </p>
          <h1 className="text-app-ink text-2xl font-semibold">{t("title")}</h1>
          <p className="text-app-ink-muted mt-1 text-sm">{t("description")}</p>
        </div>
        {canManage && (
          <Button
            onClick={() => setPanel({ kind: "create" })}
            variant="primary"
          >
            {t("createKeyWithPlus")}
          </Button>
        )}
      </div>

      <section>
        <h2 className="text-app-ink mb-4 text-base font-semibold">
          {t("activeKeys")}
          <span className="text-app-ink-muted ms-2 text-sm font-normal">
            ({activeKeys.length})
          </span>
        </h2>
        {activeKeys.length === 0 ? (
          <div className="border-app-border text-app-ink-muted rounded-lg border border-dashed p-8 text-center text-sm">
            {t("empty.noActive")}
            {canManage && (
              <>
                {" "}
                <button
                  type="button"
                  onClick={() => setPanel({ kind: "create" })}
                  className="app-focus text-app-accent rounded font-medium hover:underline"
                >
                  {t("empty.createOne")}
                </button>{" "}
                {t("empty.enableAccess")}
              </>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            {activeKeys.map((key) => (
              <ApiKeyCard
                key={key.id}
                apiKey={key}
                canManage={canManage}
                onEdit={(k) => setPanel({ kind: "edit", key: k })}
                onRevoke={(k) => {
                  setRevokeTarget(k);
                  setRevokeError(null);
                }}
                onRotate={(k) => rotateMutation.mutate(k.id)}
              />
            ))}
          </div>
        )}
      </section>

      {revokedKeys.length > 0 && (
        <section>
          <h2 className="text-app-ink mb-4 text-base font-semibold">
            {t("revokedKeys")}
            <span className="text-app-ink-muted ms-2 text-sm font-normal">
              ({revokedKeys.length})
            </span>
          </h2>
          <div className="space-y-3">
            {revokedKeys.map((key) => (
              <ApiKeyCard key={key.id} apiKey={key} canManage={canManage} />
            ))}
          </div>
        </section>
      )}

      {/* Revoke confirmation dialog */}
      {revokeTarget && (
        <div
          className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center"
          role="dialog"
          aria-modal="true"
          aria-labelledby="revoke-dialog-title"
        >
          <div className="bg-app-surface w-full max-w-sm rounded-lg p-6">
            <h3
              id="revoke-dialog-title"
              className="text-app-ink mb-2 text-base font-semibold"
            >
              {t("revokeDialog.title", { name: revokeTarget.name })}
            </h3>
            <p className="text-app-ink-muted mb-4 text-sm">
              {t("revokeDialog.description")}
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
                {revokeMutation.isPending ? t("revoking") : t("revokeKey")}
              </Button>
              <Button
                onClick={() => {
                  setRevokeTarget(null);
                  setRevokeError(null);
                }}
                disabled={revokeMutation.isPending}
              >
                {t("cancel")}
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* Create / edit slide-over */}
      {panel.kind === "create" && (
        <ApiKeyFormPanel
          mode="create"
          onClose={() => setPanel({ kind: "idle" })}
          onSaved={(result) => {
            setPanel({ kind: "idle" });
            if (result) setRotateResult(result);
          }}
        />
      )}

      {panel.kind === "edit" && (
        <ApiKeyFormPanel
          mode="edit"
          existingKey={panel.key}
          onClose={() => setPanel({ kind: "idle" })}
          onSaved={() => setPanel({ kind: "idle" })}
        />
      )}

      {/* Rotate result banner (reuses same CreatedKeyBanner) */}
      {rotateResult && (
        <CreatedKeyBanner
          result={rotateResult}
          onClose={() => setRotateResult(null)}
        />
      )}
    </div>
  );
}
