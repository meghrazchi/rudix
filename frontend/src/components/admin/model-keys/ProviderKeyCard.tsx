"use client";

import { useTranslations } from "next-intl";

import { knownReason } from "@/components/admin/model-keys/errors";
import type {
  ModelCredentialProvider,
  ModelCredentialSummary,
  VerificationReason,
} from "@/lib/schemas/model-credentials";

export type VerifyOutcome =
  | { kind: "verified" }
  | { kind: "failed"; reason: VerificationReason | null }
  | { kind: "error"; error: unknown };

function formatDate(value: string | null): string | null {
  if (!value) return null;
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? null : parsed.toLocaleString();
}

const BADGE: Record<string, string> = {
  active: "border-app-success bg-app-success-soft text-app-success",
  invalid: "border-app-danger bg-app-danger-soft text-app-danger",
  none: "border-app-border bg-app-subtle text-app-ink-muted",
};

export function ProviderKeyCard({
  provider,
  credential,
  canManage,
  busy,
  outcome,
  onSet,
  onVerify,
  onRemove,
}: {
  provider: ModelCredentialProvider;
  credential: ModelCredentialSummary | undefined;
  canManage: boolean;
  busy: boolean;
  outcome: VerifyOutcome | undefined;
  onSet: () => void;
  onVerify: () => void;
  onRemove: () => void;
}) {
  const t = useTranslations("adminModelKeys");
  const providerName = t(`providers.${provider}`);
  const state = credential?.status ?? "none";
  const verifiedAt = formatDate(credential?.last_verified_at ?? null);
  const usedAt = formatDate(credential?.last_used_at ?? null);
  const button =
    "rounded-lg border border-app-border px-3 py-1.5 text-[13px] font-semibold text-app-ink disabled:opacity-60";

  return (
    <article
      aria-label={providerName}
      className="border-app-border bg-app-surface rounded-lg border p-5"
    >
      <div className="flex items-start justify-between gap-3">
        <h2 className="text-app-ink text-lg font-semibold">{providerName}</h2>
        <span
          className={`rounded-full border px-2 py-0.5 text-[11px] font-bold ${BADGE[state]}`}
        >
          {t(`status.${state}`)}
        </span>
      </div>
      {credential ? (
        <dl className="mt-4 space-y-2 text-sm">
          <div>
            <dt className="text-app-ink-muted text-[13px] font-semibold">
              {t("card.label")}
            </dt>
            <dd className="text-app-ink font-semibold break-words">
              {credential.label}
            </dd>
          </div>
          <div>
            <dt className="text-app-ink-muted text-[13px] font-semibold">
              {t("card.key")}
            </dt>
            <dd className="text-app-ink font-mono" dir="ltr">
              {"••••"}
              {credential.last4}
            </dd>
          </div>
          <div>
            <dt className="text-app-ink-muted text-[13px] font-semibold">
              {t("card.lastVerified")}
            </dt>
            <dd className="text-app-ink">{verifiedAt ?? t("card.never")}</dd>
          </div>
          <div>
            <dt className="text-app-ink-muted text-[13px] font-semibold">
              {t("card.lastUsed")}
            </dt>
            <dd className="text-app-ink">{usedAt ?? t("card.never")}</dd>
          </div>
        </dl>
      ) : (
        <p className="text-app-ink-muted mt-4 text-sm">{t("card.noKey")}</p>
      )}
      {credential?.status === "invalid" ? (
        <p role="note" className="text-app-danger mt-3 text-[13px]">
          {t("card.invalidNote")}
        </p>
      ) : null}
      {outcome ? (
        <p
          role="status"
          className={`mt-3 text-sm ${
            outcome.kind === "verified" ? "text-app-success" : "text-app-danger"
          }`}
        >
          {outcome.kind === "verified"
            ? t("card.verifyOk")
            : outcome.kind === "failed"
              ? outcome.reason
                ? t(`reasons.${outcome.reason}`)
                : t("card.verifyFailed")
              : knownReason(outcome.error)
                ? t(`reasons.${knownReason(outcome.error)}`)
                : t("card.verifyError")}
        </p>
      ) : null}
      {canManage ? (
        <div className="mt-4 flex flex-wrap gap-2">
          <button
            type="button"
            className={button}
            disabled={busy}
            onClick={onSet}
          >
            {credential ? t("actions.rotate") : t("actions.set")}{" "}
            <span className="sr-only">{providerName}</span>
          </button>
          {credential ? (
            <>
              <button
                type="button"
                className={button}
                disabled={busy}
                onClick={onVerify}
              >
                {t("actions.verify")}{" "}
                <span className="sr-only">{providerName}</span>
              </button>
              <button
                type="button"
                className={`${button} text-app-danger`}
                disabled={busy}
                onClick={onRemove}
              >
                {t("actions.remove")}{" "}
                <span className="sr-only">{providerName}</span>
              </button>
            </>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}
