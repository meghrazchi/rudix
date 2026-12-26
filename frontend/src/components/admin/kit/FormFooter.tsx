"use client";

import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { When } from "@/components/admin/kit/When";
import { Button } from "@/components/ui/Button";
import { getApiErrorMessage } from "@/lib/api/errors";

/** End of a settings form: result of the last save, save button, last change. */
export function FormFooter({
  isDirty,
  canSave = true,
  pending,
  error,
  saved,
  updatedAt,
  onDiscard,
}: {
  isDirty: boolean;
  /** False while a value is not valid. */
  canSave?: boolean;
  pending: boolean;
  error: unknown;
  saved: boolean;
  updatedAt?: string | null;
  onDiscard?: () => void;
}) {
  const t = useTranslations("adminKit");
  return (
    <div className="space-y-4">
      {error ? (
        <Notice tone="danger">{getApiErrorMessage(error)}</Notice>
      ) : saved && !isDirty ? (
        <Notice tone="success">{t("saved")}</Notice>
      ) : null}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Button
          type="submit"
          variant="primary"
          loading={pending}
          disabled={!isDirty || !canSave}
        >
          {t("save")}
        </Button>
        {onDiscard && isDirty ? (
          <Button onClick={onDiscard} disabled={pending}>
            {t("discard")}
          </Button>
        ) : null}
        {updatedAt ? (
          <span className="text-app-ink-subtle text-sm">
            {t("lastChange")} <When value={updatedAt} />
          </span>
        ) : null}
      </div>
    </div>
  );
}
