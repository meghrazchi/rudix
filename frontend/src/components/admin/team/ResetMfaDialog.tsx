"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import type { TeamMember } from "@/lib/api/team";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

/** Owner-only confirmation with a reason (stored in the audit row). */
export function ResetMfaDialog({
  member,
  isPending,
  error,
  onConfirm,
  onCancel,
}: {
  member: TeamMember;
  isPending: boolean;
  error: string | null;
  onConfirm: (reason: string) => void;
  onCancel: () => void;
}) {
  const t = useTranslations("authMfa.reset");
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [reason, setReason] = useState("");
  // A stable close handler keeps the focus trap from re-running per render.
  const cancelRef = useRef(onCancel);
  useEffect(() => {
    cancelRef.current = onCancel;
  }, [onCancel]);
  const close = useCallback(() => cancelRef.current(), []);
  useOverlayFocus({ isOpen: true, containerRef, onClose: close });

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4">
      <div
        ref={containerRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="reset-mfa-title"
        className="w-full max-w-md rounded-2xl border border-[#d2cee6] bg-white p-6"
      >
        <h2
          id="reset-mfa-title"
          className="text-lg font-semibold text-[#2f2a46]"
        >
          {t("title")}
        </h2>
        <p className="mt-1 mb-4 text-sm text-[#4d4963]">
          {t("description", { name: member.name || member.email })}
        </p>
        <label className="block" htmlFor="reset-mfa-reason">
          <span className="mb-1 block text-xs font-medium text-[#4d4963]">
            {t("reasonLabel")}
          </span>
          <input
            id="reset-mfa-reason"
            data-overlay-autofocus="true"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={500}
            className="h-10 w-full rounded-lg border border-[#d2cee6] px-3 text-sm"
          />
        </label>
        {error ? (
          <p role="alert" className="mt-2 text-sm text-rose-700">
            {error}
          </p>
        ) : null}
        <div className="mt-4 flex justify-end gap-2">
          <button
            type="button"
            onClick={onCancel}
            className="rounded-lg border border-[#d2cee6] px-4 py-2 text-sm font-semibold"
          >
            {t("cancel")}
          </button>
          <button
            type="button"
            disabled={isPending || reason.trim().length < 3}
            onClick={() => onConfirm(reason)}
            className="rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
          >
            {isPending ? t("resetting") : t("confirm")}
          </button>
        </div>
      </div>
    </div>
  );
}
