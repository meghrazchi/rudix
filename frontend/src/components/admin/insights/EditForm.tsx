"use client";

import type { FormEventHandler, ReactNode } from "react";
import { useTranslations } from "next-intl";

import { useUnsavedChangesGuard } from "@/components/templates/FormTemplate";
import { Button } from "@/components/ui/Button";
import { getApiErrorMessage } from "@/lib/api/errors";

/** A form inside a tab: like FormTemplate, without a page heading of its own. */
export function EditForm({
  onSubmit,
  isDirty,
  save,
  onDiscard,
  result,
  children,
}: {
  onSubmit: FormEventHandler<HTMLFormElement>;
  isDirty: boolean;
  /** The mutation behind the save button. */
  save: { isPending: boolean; error: unknown };
  onDiscard: () => void;
  /** What to say after saving, while nothing new was changed. */
  result: ReactNode;
  children: ReactNode;
}) {
  const t = useTranslations("ui.form");
  useUnsavedChangesGuard(isDirty);
  return (
    <form noValidate onSubmit={onSubmit} className="max-w-[880px]">
      {children}
      {isDirty ? (
        <div className="border-app-border bg-app-surface sticky bottom-0 mt-6 flex flex-wrap items-center justify-between gap-3 border-t py-3">
          <p role="status" className="text-app-ink-muted text-sm">
            {save.error ? (
              <span className="text-app-danger">
                {getApiErrorMessage(save.error)}
              </span>
            ) : (
              t("unsavedChanges")
            )}
          </p>
          <div className="flex gap-2">
            <Button onClick={onDiscard} disabled={save.isPending}>
              {t("discard")}
            </Button>
            <Button type="submit" variant="primary" loading={save.isPending}>
              {t("save")}
            </Button>
          </div>
        </div>
      ) : result ? (
        <p className="text-app-ink-muted mt-4 text-sm">{result}</p>
      ) : null}
    </form>
  );
}
