"use client";

import { Button } from "@/components/ui/Button";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  createServiceAccount,
  updateServiceAccount,
  VALID_ENVIRONMENTS,
  VALID_SCOPES,
  type ServiceAccount,
} from "@/lib/api/service-accounts";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  SCOPE_LABELS,
  ENV_LABELS,
} from "@/components/admin/service-accounts/svcShared";
import { queryKeys } from "@/lib/api/query";

export function AccountFormPanel({
  mode,
  existing,
  onClose,
  onSaved,
}: {
  mode: "create" | "edit";
  existing?: ServiceAccount;
  onClose: () => void;
  onSaved: (account: ServiceAccount) => void;
}) {
  const [name, setName] = useState(existing?.name ?? "");
  const [description, setDescription] = useState(existing?.description ?? "");
  const [environment, setEnvironment] = useState<string>(
    existing?.environment ?? "production",
  );
  const [selectedScopes, setSelectedScopes] = useState<Set<string>>(
    new Set(existing?.scopes ?? []),
  );
  const [error, setError] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const createMutation = useMutation({
    mutationFn: () =>
      createServiceAccount({
        name: name.trim(),
        description: description.trim() || null,
        environment: environment as ServiceAccount["environment"],
        scopes: Array.from(selectedScopes),
      }),
    onSuccess: (account) => {
      queryClient.invalidateQueries({
        queryKey: queryKeys.adminServiceAccounts.list,
      });
      onSaved(account);
    },
    onError: (err) => setError(getApiErrorMessage(err)),
  });

  const updateMutation = useMutation({
    mutationFn: () =>
      updateServiceAccount(existing!.id, {
        name: name.trim(),
        description: description.trim() || null,
        environment: environment as ServiceAccount["environment"],
      }),
    onSuccess: (account) => {
      queryClient.invalidateQueries({
        queryKey: queryKeys.adminServiceAccounts.list,
      });
      onSaved(account);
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
          {mode === "create"
            ? "Create Service Account"
            : "Edit Service Account"}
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
              placeholder="e.g. CI pipeline, Connector sync"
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
              Environment
            </label>
            <Select
              value={environment}
              onChange={(e) => setEnvironment(e.target.value)}
            >
              {VALID_ENVIRONMENTS.map((env) => (
                <option key={env} value={env}>
                  {ENV_LABELS[env] ?? env}
                </option>
              ))}
            </Select>
          </div>

          {mode === "create" && (
            <div>
              <p className="text-app-ink mb-2 text-sm font-medium">Scopes</p>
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
                      {SCOPE_LABELS[scope] ?? scope}
                    </span>
                  </label>
                ))}
              </div>
              <p className="text-app-ink-muted mt-1 text-[13px]">
                Scopes apply to all tokens issued for this service account.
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
              ? "Saving…"
              : mode === "create"
                ? "Create account"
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
