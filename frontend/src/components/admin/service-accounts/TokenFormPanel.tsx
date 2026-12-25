"use client";

import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { useState, type FormEvent } from "react";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  createToken,
  type ServiceAccount,
  type ServiceAccountTokenCreated,
} from "@/lib/api/service-accounts";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

export function TokenFormPanel({
  account,
  onClose,
  onCreated,
}: {
  account: ServiceAccount;
  onClose: () => void;
  onCreated: (result: ServiceAccountTokenCreated) => void;
}) {
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const { runWithStepUp } = useStepUp();

  const createMutation = useMutation({
    mutationFn: () =>
      runWithStepUp(() => createToken(account.id, { name: name.trim() })),
    onSuccess: (result) => {
      queryClient.invalidateQueries({
        queryKey: queryKeys.adminServiceAccounts.tokens(account.id),
      });
      onCreated(result);
    },
    onError: (err) =>
      isStepUpCancelledError(err)
        ? undefined
        : setError(getApiErrorMessage(err)),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    createMutation.mutate();
  }

  return (
    <aside className="border-app-border bg-app-surface fixed inset-y-0 end-0 z-40 flex w-full max-w-md flex-col border-s shadow-xl">
      <div className="border-app-border flex items-center justify-between border-b px-6 py-4">
        <h2 className="text-app-ink text-lg font-semibold">
          Issue Token
          <span className="text-app-ink-muted ms-2 text-sm font-normal">
            for {account.name}
          </span>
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
              Token name <span className="text-app-danger">*</span>
            </label>
            <Input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={256}
              required
              placeholder="e.g. Primary, GitHub Actions"
            />
          </div>
          <p className="text-app-ink-muted text-[13px]">
            The token will inherit all scopes of the service account. It will be
            shown once — copy it before closing.
          </p>
        </div>

        {error && (
          <p className="bg-app-danger-soft text-app-danger mx-6 mb-3 rounded-lg px-3 py-2 text-sm">
            {error}
          </p>
        )}

        <div className="border-app-border flex gap-3 border-t px-6 py-4">
          <Button
            type="submit"
            disabled={createMutation.isPending || !name.trim()}
            variant="primary"
          >
            {createMutation.isPending ? "Issuing…" : "Issue token"}
          </Button>
          <Button onClick={onClose} disabled={createMutation.isPending}>
            Cancel
          </Button>
        </div>
      </form>
    </aside>
  );
}
