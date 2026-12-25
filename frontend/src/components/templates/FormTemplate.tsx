"use client";

import { useEffect, type FormEventHandler, type ReactNode } from "react";
import { useTranslations } from "next-intl";

import { PageContainer } from "@/components/templates/PageContainer";
import { Button } from "@/components/ui/Button";
import { PageHeader, type PageHeaderProps } from "@/components/ui/PageHeader";

export type FormTemplateProps = PageHeaderProps & {
  /** `form.handleSubmit(save)` from React Hook Form. */
  onSubmit: FormEventHandler<HTMLFormElement>;
  /** `form.formState.isDirty`: shows the save bar and guards leaving. */
  isDirty: boolean;
  isSaving?: boolean;
  /** `() => form.reset()`. */
  onDiscard: () => void;
  /** Error of the last save, translated. */
  error?: string | null;
  /** "Changed by ... on ..." or a link to the history. */
  history?: ReactNode;
  /** FormSection elements. */
  children: ReactNode;
};

/** Asks before the browser leaves a page with unsaved changes. */
export function useUnsavedChangesGuard(isDirty: boolean): void {
  useEffect(() => {
    if (!isDirty) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [isDirty]);
}

/** Sections of fields with a save bar that appears once something changed. */
export function FormTemplate({
  onSubmit,
  isDirty,
  isSaving = false,
  onDiscard,
  error,
  history,
  children,
  ...header
}: FormTemplateProps) {
  const t = useTranslations("ui");
  useUnsavedChangesGuard(isDirty);
  return (
    <PageContainer width="narrow">
      <PageHeader {...header} />
      <form onSubmit={onSubmit} noValidate>
        {children}
        {history ? (
          <div className="text-app-ink-subtle mt-6 text-sm">{history}</div>
        ) : null}
        {isDirty ? (
          <div className="border-app-border bg-app-surface sticky bottom-0 mt-6 flex flex-wrap items-center justify-between gap-3 border-t py-3">
            <p role="status" className="text-app-ink-muted text-sm">
              {error ? (
                <span className="text-app-danger">{error}</span>
              ) : (
                t("form.unsavedChanges")
              )}
            </p>
            <div className="flex gap-2">
              <Button onClick={onDiscard} disabled={isSaving}>
                {t("form.discard")}
              </Button>
              <Button type="submit" variant="primary" loading={isSaving}>
                {t("form.save")}
              </Button>
            </div>
          </div>
        ) : null}
      </form>
    </PageContainer>
  );
}
