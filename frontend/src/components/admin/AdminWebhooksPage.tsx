"use client";

import { Input, Select, Textarea } from "@/components/ui/Input";
import { Button } from "@/components/ui/Button";
import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import {
  createWebhook,
  deleteWebhook,
  listWebhookDeliveries,
  listWebhooks,
  rotateWebhookSecret,
  testWebhook,
  updateWebhook,
  WEBHOOK_EVENT_LABELS,
  WEBHOOK_EVENT_TYPES,
  type Webhook,
  type WebhookCreated,
  type WebhookDelivery,
} from "@/lib/api/webhooks";
import { getApiErrorMessage } from "@/lib/api/errors";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { queryKeys } from "@/lib/api/query";
import { usePermissions } from "@/lib/use-permissions";

const QUERY_WEBHOOKS = queryKeys.admin.webhooks;

function CopyButton({ value }: { value: string }) {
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
      {copied ? "Copied!" : "Copy secret"}
    </Button>
  );
}

function CreatedSecretBanner({
  result,
  onClose,
}: {
  result: WebhookCreated;
  onClose: () => void;
}) {
  return (
    <div
      className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center"
      role="dialog"
      aria-modal="true"
      aria-labelledby="webhook-secret-title"
    >
      <div className="bg-app-surface w-full max-w-lg rounded-lg p-6">
        <h3
          id="webhook-secret-title"
          className="text-app-ink mb-1 text-base font-semibold"
        >
          Signing secret — copy it now
        </h3>
        <p className="text-app-ink-muted mb-4 text-sm">
          This is the only time the full secret is shown. Use it to verify
          webhook signatures on your receiver.
        </p>
        <div className="border-app-border bg-app-surface mb-4 flex items-center gap-2 rounded-lg border px-3 py-2">
          <code className="text-app-ink flex-1 font-mono text-sm break-all">
            {result.raw_secret}
          </code>
          <CopyButton value={result.raw_secret} />
        </div>
        <div className="text-app-ink-muted mb-4 text-sm">
          <span className="text-app-ink font-medium">Prefix:</span>{" "}
          <code className="font-mono">{result.secret_prefix}…</code>
          <span className="text-app-ink ms-4 font-medium">URL:</span>{" "}
          <span className="break-all">{result.url}</span>
        </div>
        <Button onClick={onClose} variant="primary">
          Done
        </Button>
      </div>
    </div>
  );
}

function WebhookFormPanel({
  mode,
  existing,
  onClose,
  onSaved,
}: {
  mode: "create" | "edit";
  existing?: Webhook;
  onClose: () => void;
  onSaved: (result?: WebhookCreated) => void;
}) {
  const [name, setName] = useState(existing?.name ?? "");
  const [description, setDescription] = useState(existing?.description ?? "");
  const [url, setUrl] = useState(existing?.url ?? "");
  const [selectedEvents, setSelectedEvents] = useState<Set<string>>(
    new Set(existing?.event_types ?? []),
  );
  const [status, setStatus] = useState<"active" | "disabled">(
    existing?.status ?? "active",
  );
  const [maxAttempts, setMaxAttempts] = useState(
    existing?.retry_policy.max_attempts ?? 5,
  );
  const [backoffSeconds, setBackoffSeconds] = useState(
    existing?.retry_policy.backoff_seconds ?? 60,
  );
  const [error, setError] = useState<string | null>(null);

  const queryClient = useQueryClient();

  const createMutation = useMutation({
    mutationFn: () =>
      createWebhook({
        name: name.trim(),
        description: description.trim() || null,
        url: url.trim(),
        event_types: Array.from(selectedEvents),
        retry_policy: {
          max_attempts: maxAttempts,
          backoff_seconds: backoffSeconds,
        },
      }),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: QUERY_WEBHOOKS });
      onSaved(result);
    },
    onError: (err) => setError(getApiErrorMessage(err)),
  });

  const updateMutation = useMutation({
    mutationFn: () =>
      updateWebhook(existing!.id, {
        name: name.trim(),
        description: description.trim() || null,
        url: url.trim(),
        event_types: Array.from(selectedEvents),
        status,
        retry_policy: {
          max_attempts: maxAttempts,
          backoff_seconds: backoffSeconds,
        },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_WEBHOOKS });
      onSaved();
    },
    onError: (err) => setError(getApiErrorMessage(err)),
  });

  const isPending = createMutation.isPending || updateMutation.isPending;

  function toggleEvent(type: string, checked: boolean) {
    setSelectedEvents((prev) => {
      const next = new Set(prev);
      if (checked) next.add(type);
      else next.delete(type);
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
          {mode === "create" ? "Create Webhook" : "Edit Webhook"}
        </h2>
        <button
          type="button"
          onClick={onClose}
          className="app-focus text-app-ink-muted hover:text-app-ink rounded"
          aria-label="Close"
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
              Name <span className="text-app-danger">*</span>
            </label>
            <Input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={256}
              required
              placeholder="e.g. Document events"
            />
          </div>

          <div>
            <label className="text-app-ink mb-1 block text-sm font-medium">
              Description
            </label>
            <Textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
              maxLength={1024}
              className="resize-none"
              placeholder="Optional description"
            />
          </div>

          <div>
            <label className="text-app-ink mb-1 block text-sm font-medium">
              Destination URL <span className="text-app-danger">*</span>
            </label>
            <Input
              type="url"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              maxLength={2048}
              required
              placeholder="https://your-server.example.com/webhook"
            />
          </div>

          <div>
            <p className="text-app-ink mb-2 text-sm font-medium">
              Events to subscribe
            </p>
            <div className="bg-app-surface space-y-2 rounded-lg p-3">
              {WEBHOOK_EVENT_TYPES.map((type) => (
                <label
                  key={type}
                  className="flex cursor-pointer items-center gap-2"
                >
                  <input
                    type="checkbox"
                    className="app-focus accent-app-accent h-4 w-4 shrink-0"
                    checked={selectedEvents.has(type)}
                    onChange={(e) => toggleEvent(type, e.target.checked)}
                  />
                  <span className="text-app-ink text-sm">
                    {WEBHOOK_EVENT_LABELS[type]}
                  </span>
                </label>
              ))}
            </div>
          </div>

          {mode === "edit" && (
            <div>
              <label className="text-app-ink mb-1 block text-sm font-medium">
                Status
              </label>
              <Select
                value={status}
                onChange={(e) =>
                  setStatus(e.target.value as "active" | "disabled")
                }
              >
                <option value="active">Active</option>
                <option value="disabled">Disabled</option>
              </Select>
            </div>
          )}

          <details className="border-app-border rounded-lg border">
            <summary className="text-app-ink cursor-pointer px-3 py-2 text-sm font-medium">
              Retry policy
            </summary>
            <div className="space-y-3 px-3 pt-1 pb-3">
              <div>
                <label className="text-app-ink-muted mb-1 block text-[13px]">
                  Max attempts (1–10)
                </label>
                <Input
                  type="number"
                  min={1}
                  max={10}
                  value={maxAttempts}
                  onChange={(e) => setMaxAttempts(Number(e.target.value))}
                />
              </div>
              <div>
                <label className="text-app-ink-muted mb-1 block text-[13px]">
                  Backoff seconds (1–3600)
                </label>
                <Input
                  type="number"
                  min={1}
                  max={3600}
                  value={backoffSeconds}
                  onChange={(e) => setBackoffSeconds(Number(e.target.value))}
                />
              </div>
            </div>
          </details>
        </div>

        {error && (
          <p className="bg-app-danger-soft text-app-danger mx-6 mb-3 rounded-lg px-3 py-2 text-sm">
            {error}
          </p>
        )}

        <div className="border-app-border flex gap-3 border-t px-6 py-4">
          <Button
            type="submit"
            disabled={isPending || !name.trim() || !url.trim()}
            variant="primary"
          >
            {isPending
              ? "Saving…"
              : mode === "create"
                ? "Create webhook"
                : "Save changes"}
          </Button>
          <Button onClick={onClose} disabled={isPending}>
            Cancel
          </Button>
        </div>
      </form>
    </aside>
  );
}

function DeliveryStatusBadge({
  status,
}: {
  status: WebhookDelivery["status"];
}) {
  if (status === "delivered") {
    return (
      <span className="text-app-ink-muted text-[13px] font-medium">
        Delivered
      </span>
    );
  }
  if (status === "failed") {
    return (
      <span className="text-app-danger text-[13px] font-medium">Failed</span>
    );
  }
  return (
    <span className="text-app-warning text-[13px] font-medium">Pending</span>
  );
}

function DeliveryLogDrawer({
  webhook,
  onClose,
}: {
  webhook: Webhook;
  onClose: () => void;
}) {
  const deliveriesQuery = useQuery({
    queryKey: queryKeys.admin.webhookDeliveries(webhook.id),
    queryFn: () => listWebhookDeliveries(webhook.id),
  });

  const deliveries = deliveriesQuery.data?.items ?? [];

  return (
    <div
      className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-end"
      role="dialog"
      aria-modal="true"
      aria-labelledby="delivery-log-title"
    >
      <div className="bg-app-surface flex h-full w-full max-w-lg flex-col">
        <div className="border-app-border flex items-center justify-between border-b px-6 py-4">
          <div>
            <h2
              id="delivery-log-title"
              className="text-app-ink text-base font-semibold"
            >
              Delivery log — {webhook.name}
            </h2>
            <p className="text-app-ink-muted text-[13px]">
              Last 50 deliveries, most recent first
            </p>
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

        <div className="flex-1 overflow-y-auto px-4 py-4">
          {deliveriesQuery.isLoading && (
            <p className="text-app-ink-muted text-center text-sm">Loading…</p>
          )}
          {deliveriesQuery.isError && (
            <p className="text-app-danger text-center text-sm">
              {getApiErrorMessage(deliveriesQuery.error)}
            </p>
          )}
          {!deliveriesQuery.isLoading && deliveries.length === 0 && (
            <p className="text-app-ink-muted text-center text-sm">
              No deliveries yet.
            </p>
          )}
          {deliveries.map((d) => (
            <div
              key={d.id}
              className="border-app-border bg-app-surface mb-3 rounded-lg border p-4"
            >
              <div className="mb-1 flex items-center gap-2">
                <DeliveryStatusBadge status={d.status} />
                <span className="text-app-ink text-[13px] font-medium">
                  {d.event_type}
                </span>
                {d.http_status_code !== null && (
                  <span className="text-app-ink-muted text-[13px]">
                    HTTP {d.http_status_code}
                  </span>
                )}
                <span className="text-app-ink-muted ms-auto text-[13px]">
                  {new Date(d.created_at).toLocaleString()}
                </span>
              </div>
              {d.error_message && (
                <p className="text-app-danger mt-1 text-[13px]">
                  {d.error_message}
                </p>
              )}
              {d.response_body && (
                <details className="mt-2">
                  <summary className="text-app-ink-muted cursor-pointer text-[13px]">
                    Response body
                  </summary>
                  <pre className="bg-app-subtle text-app-ink mt-1 overflow-x-auto rounded p-2 text-[13px]">
                    {d.response_body}
                  </pre>
                </details>
              )}
              <p className="text-app-ink-muted mt-1 text-[13px]">
                Attempts: {d.attempt_count}
                {d.next_retry_at && (
                  <>
                    {" "}
                    · Next retry: {new Date(d.next_retry_at).toLocaleString()}
                  </>
                )}
              </p>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function WebhookCard({
  webhook,
  canManage,
  onEdit,
  onDelete,
  onRotate,
  onTest,
  onViewLog,
}: {
  webhook: Webhook;
  canManage: boolean;
  onEdit: (w: Webhook) => void;
  onDelete: (w: Webhook) => void;
  onRotate: (w: Webhook) => void;
  onTest: (w: Webhook) => void;
  onViewLog: (w: Webhook) => void;
}) {
  const isDisabled = webhook.status === "disabled";

  return (
    <div
      className={`rounded-lg border p-5 ${
        isDisabled
          ? "border-app-border bg-app-surface opacity-70"
          : "border-app-border bg-app-surface"
      }`}
    >
      <div className="mb-2 flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-app-ink font-semibold">{webhook.name}</span>
            {isDisabled ? (
              <span className="text-app-warning text-[13px] font-medium">
                Disabled
              </span>
            ) : (
              <span className="text-app-ink-muted text-[13px] font-medium">
                Active
              </span>
            )}
          </div>
          {webhook.description && (
            <p className="text-app-ink-muted mt-0.5 text-sm">
              {webhook.description}
            </p>
          )}
        </div>
      </div>

      <div className="text-app-ink-muted mb-3 flex flex-wrap items-center gap-3 text-[13px]">
        <span className="break-all">
          URL: <span className="text-app-ink font-mono">{webhook.url}</span>
        </span>
        <span>
          Secret prefix:{" "}
          <code className="text-app-ink font-mono">
            {webhook.secret_prefix}…
          </code>
        </span>
        <span>
          Retries: {webhook.retry_policy.max_attempts} ×{" "}
          {webhook.retry_policy.backoff_seconds}s
        </span>
      </div>

      {webhook.event_types.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-1">
          {webhook.event_types.map((e) => (
            <span
              key={e}
              className="bg-app-subtle text-app-ink rounded px-2 py-0.5 text-[13px]"
            >
              {e}
            </span>
          ))}
        </div>
      )}

      <div className="flex flex-wrap gap-3">
        <button
          type="button"
          onClick={() => onViewLog(webhook)}
          className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
        >
          Delivery log
        </button>
        {canManage && (
          <>
            <button
              type="button"
              onClick={() => onEdit(webhook)}
              className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
            >
              Edit
            </button>
            <button
              type="button"
              onClick={() => onRotate(webhook)}
              className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
            >
              Rotate secret
            </button>
            {!isDisabled && (
              <button
                type="button"
                onClick={() => onTest(webhook)}
                className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
              >
                Send test
              </button>
            )}
            <button
              type="button"
              onClick={() => onDelete(webhook)}
              className="app-focus text-app-danger rounded text-sm font-medium hover:underline"
            >
              Delete
            </button>
          </>
        )}
      </div>
    </div>
  );
}

type PanelState =
  | { kind: "idle" }
  | { kind: "create" }
  | { kind: "edit"; webhook: Webhook }
  | { kind: "created"; result: WebhookCreated };

export function AdminWebhooksPage() {
  const { hasPermission } = usePermissions();
  const canList = hasPermission("webhooks:list");
  const canManage =
    hasPermission("webhooks:create") && hasPermission("webhooks:delete");

  const [panel, setPanel] = useState<PanelState>({ kind: "idle" });
  const [deleteTarget, setDeleteTarget] = useState<Webhook | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [logTarget, setLogTarget] = useState<Webhook | null>(null);
  const [testResult, setTestResult] = useState<string | null>(null);
  const [secretResult, setSecretResult] = useState<WebhookCreated | null>(null);

  const queryClient = useQueryClient();

  const webhooksQuery = useQuery({
    queryKey: QUERY_WEBHOOKS,
    queryFn: listWebhooks,
    enabled: canList,
  });

  const deleteMutation = useMutation({
    mutationFn: (webhookId: string) => deleteWebhook(webhookId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_WEBHOOKS });
      setDeleteTarget(null);
      setDeleteError(null);
    },
    onError: (err) => setDeleteError(getApiErrorMessage(err)),
  });

  const rotateMutation = useMutation({
    mutationFn: (webhookId: string) => rotateWebhookSecret(webhookId),
    onMutate: () => setTestResult(null),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: QUERY_WEBHOOKS });
      setSecretResult(result);
    },
    onError: (err) => setTestResult(`Error: ${getApiErrorMessage(err)}`),
  });

  const testMutation = useMutation({
    mutationFn: (webhookId: string) => testWebhook(webhookId),
    onSuccess: (result) => {
      const delivery = result.items[0];
      if (delivery) {
        setTestResult(
          delivery.status === "delivered"
            ? `Test delivery succeeded (HTTP ${delivery.http_status_code ?? "—"})`
            : `Test delivery failed${delivery.error_message ? `: ${delivery.error_message}` : delivery.http_status_code ? ` (HTTP ${delivery.http_status_code})` : ""}`,
        );
      }
      queryClient.invalidateQueries({ queryKey: QUERY_WEBHOOKS });
    },
    onError: (err) => setTestResult(`Error: ${getApiErrorMessage(err)}`),
  });

  const sendTest = (webhook: Webhook) => testMutation.mutate(webhook.id);

  if (!canList) {
    return (
      <ForbiddenState
        title="Webhooks"
        description="You need the webhooks:list permission to access this page."
        backHref="/dashboard"
      />
    );
  }

  if (webhooksQuery.isLoading) return <LoadingState />;

  if (webhooksQuery.isError) {
    if (isForbiddenError(webhooksQuery.error)) {
      return (
        <ForbiddenState
          title="Webhooks"
          description="You do not have access to webhook management."
          requestId={extractRequestIdFromError(webhooksQuery.error)}
          backHref="/dashboard"
        />
      );
    }
    return <ErrorState description={getApiErrorMessage(webhooksQuery.error)} />;
  }

  const webhooks = webhooksQuery.data?.items ?? [];
  const active = webhooks.filter((w) => w.status === "active");
  const disabled = webhooks.filter((w) => w.status === "disabled");

  return (
    <div className="mx-auto max-w-4xl space-y-8 px-4 py-8">
      <div className="flex items-start justify-between">
        <div>
          <p className="text-app-ink-muted mb-1 text-[13px] font-semibold">
            Admin
          </p>
          <h1 className="text-app-ink text-2xl font-semibold">Webhooks</h1>
          <p className="text-app-ink-muted mt-1 text-sm">
            Receive signed HTTP notifications when events happen in Rudix.
          </p>
        </div>
        {canManage && (
          <Button
            onClick={() => setPanel({ kind: "create" })}
            variant="primary"
          >
            + Add webhook
          </Button>
        )}
      </div>

      {testResult && (
        <div
          className={`rounded-lg px-4 py-3 text-sm ${
            testResult.startsWith("Test delivery succeeded")
              ? "bg-app-subtle text-app-success"
              : "bg-app-danger-soft text-app-danger"
          }`}
        >
          {testResult}
          <button
            type="button"
            onClick={() => setTestResult(null)}
            className="app-focus ms-3 rounded font-medium underline"
          >
            Dismiss
          </button>
        </div>
      )}

      <section>
        <h2 className="text-app-ink mb-4 text-base font-semibold">
          Active webhooks
          <span className="text-app-ink-muted ms-2 text-sm font-normal">
            ({active.length})
          </span>
        </h2>
        {active.length === 0 ? (
          <div className="border-app-border text-app-ink-muted rounded-lg border border-dashed p-8 text-center text-sm">
            No active webhooks.
            {canManage && (
              <>
                {" "}
                <button
                  type="button"
                  onClick={() => setPanel({ kind: "create" })}
                  className="app-focus text-app-accent rounded font-medium hover:underline"
                >
                  Add one
                </button>{" "}
                to start receiving event notifications.
              </>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            {active.map((w) => (
              <WebhookCard
                key={w.id}
                webhook={w}
                canManage={canManage}
                onEdit={(wh) => setPanel({ kind: "edit", webhook: wh })}
                onDelete={(wh) => {
                  setDeleteTarget(wh);
                  setDeleteError(null);
                }}
                onRotate={(wh) => rotateMutation.mutate(wh.id)}
                onTest={sendTest}
                onViewLog={(wh) => setLogTarget(wh)}
              />
            ))}
          </div>
        )}
      </section>

      {disabled.length > 0 && (
        <section>
          <h2 className="text-app-ink mb-4 text-base font-semibold">
            Disabled webhooks
            <span className="text-app-ink-muted ms-2 text-sm font-normal">
              ({disabled.length})
            </span>
          </h2>
          <div className="space-y-3">
            {disabled.map((w) => (
              <WebhookCard
                key={w.id}
                webhook={w}
                canManage={canManage}
                onEdit={(wh) => setPanel({ kind: "edit", webhook: wh })}
                onDelete={(wh) => {
                  setDeleteTarget(wh);
                  setDeleteError(null);
                }}
                onRotate={(wh) => rotateMutation.mutate(wh.id)}
                onTest={sendTest}
                onViewLog={(wh) => setLogTarget(wh)}
              />
            ))}
          </div>
        </section>
      )}

      {/* Delete confirmation dialog */}
      {deleteTarget && (
        <div
          className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center"
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-webhook-title"
        >
          <div className="bg-app-surface w-full max-w-sm rounded-lg p-6">
            <h3
              id="delete-webhook-title"
              className="text-app-ink mb-2 text-base font-semibold"
            >
              Delete &ldquo;{deleteTarget.name}&rdquo;?
            </h3>
            <p className="text-app-ink-muted mb-4 text-sm">
              The webhook and its delivery history will be permanently removed.
              This cannot be undone.
            </p>
            {deleteError && (
              <p className="bg-app-danger-soft text-app-danger mb-3 rounded-lg px-3 py-2 text-sm">
                {deleteError}
              </p>
            )}
            <div className="flex gap-3">
              <Button
                onClick={() => deleteMutation.mutate(deleteTarget.id)}
                disabled={deleteMutation.isPending}
                variant="danger"
              >
                {deleteMutation.isPending ? "Deleting…" : "Delete webhook"}
              </Button>
              <Button
                onClick={() => {
                  setDeleteTarget(null);
                  setDeleteError(null);
                }}
                disabled={deleteMutation.isPending}
              >
                Cancel
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* Create / edit slide-over */}
      {panel.kind === "create" && (
        <WebhookFormPanel
          mode="create"
          onClose={() => setPanel({ kind: "idle" })}
          onSaved={(result) => {
            setPanel({ kind: "idle" });
            if (result) setSecretResult(result);
          }}
        />
      )}

      {panel.kind === "edit" && (
        <WebhookFormPanel
          mode="edit"
          existing={panel.webhook}
          onClose={() => setPanel({ kind: "idle" })}
          onSaved={() => setPanel({ kind: "idle" })}
        />
      )}

      {/* New / rotated secret banner */}
      {secretResult && (
        <CreatedSecretBanner
          result={secretResult}
          onClose={() => setSecretResult(null)}
        />
      )}

      {/* Delivery log drawer */}
      {logTarget && (
        <DeliveryLogDrawer
          webhook={logTarget}
          onClose={() => setLogTarget(null)}
        />
      )}
    </div>
  );
}
