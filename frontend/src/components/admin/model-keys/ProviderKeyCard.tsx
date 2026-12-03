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
  active: "border-emerald-100 bg-emerald-50 text-emerald-700",
  invalid: "border-rose-100 bg-rose-50 text-rose-700",
  none: "border-slate-200 bg-slate-50 text-slate-600",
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
    "rounded-lg border border-[#c7c4d8] px-3 py-1.5 text-xs font-semibold text-[#2a2640] disabled:opacity-60";

  return (
    <article
      aria-label={providerName}
      className="rounded-2xl border border-[#d7d4e8] bg-white p-5 shadow-sm"
    >
      <div className="flex items-start justify-between gap-3">
        <h2 className="text-lg font-bold text-[#2a2640]">{providerName}</h2>
        <span
          className={`rounded-full border px-2 py-0.5 text-[11px] font-bold ${BADGE[state]}`}
        >
          {t(`status.${state}`)}
        </span>
      </div>
      {credential ? (
        <dl className="mt-4 space-y-2 text-sm">
          <div>
            <dt className="text-xs font-semibold tracking-wide text-[#68647b] uppercase">
              {t("card.label")}
            </dt>
            <dd className="font-semibold break-words text-[#2a2640]">
              {credential.label}
            </dd>
          </div>
          <div>
            <dt className="text-xs font-semibold tracking-wide text-[#68647b] uppercase">
              {t("card.key")}
            </dt>
            <dd className="font-mono text-[#2a2640]" dir="ltr">
              {"••••"}
              {credential.last4}
            </dd>
          </div>
          <div>
            <dt className="text-xs font-semibold tracking-wide text-[#68647b] uppercase">
              {t("card.lastVerified")}
            </dt>
            <dd className="text-[#2a2640]">{verifiedAt ?? t("card.never")}</dd>
          </div>
          <div>
            <dt className="text-xs font-semibold tracking-wide text-[#68647b] uppercase">
              {t("card.lastUsed")}
            </dt>
            <dd className="text-[#2a2640]">{usedAt ?? t("card.never")}</dd>
          </div>
        </dl>
      ) : (
        <p className="mt-4 text-sm text-[#68647b]">{t("card.noKey")}</p>
      )}
      {credential?.status === "invalid" ? (
        <p role="note" className="mt-3 text-xs text-rose-700">
          {t("card.invalidNote")}
        </p>
      ) : null}
      {outcome ? (
        <p
          role="status"
          className={`mt-3 text-sm ${
            outcome.kind === "verified" ? "text-emerald-700" : "text-rose-700"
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
                className={`${button} text-rose-700`}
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
