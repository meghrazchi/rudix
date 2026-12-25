"use client";

import { Button } from "@/components/ui/Button";
import { type ServiceAccountTokenCreated } from "@/lib/api/service-accounts";
import { CopyButton } from "@/components/admin/service-accounts/svcShared";

export function CreatedTokenBanner({
  result,
  onClose,
}: {
  result: ServiceAccountTokenCreated;
  onClose: () => void;
}) {
  return (
    <div
      className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center"
      role="dialog"
      aria-modal="true"
      aria-labelledby="created-token-title"
    >
      <div className="bg-app-surface w-full max-w-lg rounded-lg p-6">
        <h3
          id="created-token-title"
          className="text-app-ink mb-1 text-base font-semibold"
        >
          Token created — copy it now
        </h3>
        <p className="text-app-ink-muted mb-4 text-sm">
          This is the only time the full token is shown. Store it somewhere
          safe.
        </p>
        <div className="border-app-border bg-app-surface mb-4 flex items-center gap-2 rounded-lg border px-3 py-2">
          <code className="text-app-ink flex-1 font-mono text-sm break-all">
            {result.raw_token}
          </code>
          <CopyButton value={result.raw_token} />
        </div>
        <div className="text-app-ink-muted mb-4 text-sm">
          <span className="text-app-ink font-medium">Prefix:</span>{" "}
          <code className="font-mono">{result.token_prefix}</code>
        </div>
        <Button onClick={onClose} variant="primary">
          Done
        </Button>
      </div>
    </div>
  );
}
