"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { Disclosure } from "@/components/admin/kit/Section";
import {
  readObject,
  readVariables,
  toJson,
} from "@/components/settings/prompts/promptText";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { Input, Textarea } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  createPromptTemplateDraft,
  previewPromptTemplate,
  publishPromptTemplateVersion,
  rollbackPromptTemplate,
  submitPromptTemplateVersionForReview,
  updatePromptTemplateVersion,
} from "@/lib/api/prompt-templates";
import type { PromptTemplateVersion } from "@/lib/schemas/prompt-templates";

export type PromptChange =
  | "drafted"
  | "saved"
  | "sent"
  | "published"
  | "restored";

/**
 * One version of an instruction. A published version cannot be changed; a
 * draft can, and is saved before it is sent for review or published.
 */
export function PromptEditor({
  version,
  onChanged,
}: {
  version: PromptTemplateVersion;
  /** `next` is the version to show from now on. */
  onChanged: (change: PromptChange, next: number) => void;
}) {
  const t = useTranslations("adminPrompts");
  const { template_key: key, version_number: number } = version;
  const locked = version.state === "published";
  const start = {
    content: version.content,
    variables: toJson(version.variables),
    schema: toJson(version.variable_schema),
    context: toJson(version.preview_context),
    note: version.change_note ?? "",
  };
  const [draft, setDraft] = useState(start);
  const [confirming, setConfirming] = useState<"publish" | "restore" | null>(
    null,
  );
  const set = (change: Partial<typeof draft>) =>
    setDraft((current) => ({ ...current, ...change }));

  const variables = readVariables(draft.variables);
  const schema = readObject(draft.schema);
  const context = readObject(draft.context);
  const valid =
    draft.content.trim() !== "" &&
    variables !== null &&
    schema !== null &&
    context !== null;
  const dirty = (Object.keys(start) as (keyof typeof start)[]).some(
    (field) => draft[field] !== start[field],
  );
  const note = draft.note.trim() || null;

  const actions = {
    drafted: () =>
      createPromptTemplateDraft(key, {
        source_version_number: number,
        change_note: note,
      }),
    saved: () =>
      updatePromptTemplateVersion(key, number, {
        content: draft.content,
        variables: variables!,
        variable_schema: schema!,
        preview_context: context!,
        change_note: note,
      }),
    sent: () => submitPromptTemplateVersionForReview(key, number),
    published: () =>
      publishPromptTemplateVersion(key, number, { change_note: note }),
    restored: () =>
      rollbackPromptTemplate(key, {
        version_number: number,
        change_note: t("restoredNote", { version: number }),
      }),
  };
  const mutation = useMutation({
    mutationFn: (change: PromptChange) => actions[change](),
    onSuccess: (next, change) => {
      setConfirming(null);
      onChanged(change, next.version_number);
    },
  });
  const preview = useMutation({
    mutationFn: () =>
      previewPromptTemplate(key, {
        version_number: number,
        content: draft.content,
        variables,
        variable_schema: schema,
        context: context!,
      }),
  });
  const pending = (change: PromptChange) =>
    mutation.isPending && mutation.variables === change;
  const failure = mutation.error ?? preview.error;

  const json = (field: "variables" | "schema" | "context", bad: boolean) => (
    <Field
      label={t(`fields.${field}`)}
      hint={t(`hints.${field}`)}
      error={bad ? t(`errors.${field}`) : null}
    >
      <Textarea
        dir="ltr"
        rows={8}
        spellCheck={false}
        className="font-mono"
        value={draft[field]}
        readOnly={locked && field !== "context"}
        onChange={(event) => set({ [field]: event.target.value })}
      />
    </Field>
  );

  return (
    <form
      className="max-w-4xl space-y-5"
      onSubmit={(event) => {
        event.preventDefault();
        mutation.mutate("saved");
      }}
    >
      {locked ? <Notice tone="info">{t("locked")}</Notice> : null}
      <Field label={t("fields.content")}>
        <Textarea
          dir="auto"
          rows={16}
          className="font-mono"
          maxLength={64_000}
          readOnly={locked}
          value={draft.content}
          onChange={(event) => set({ content: event.target.value })}
        />
      </Field>
      <Disclosure label={t("values")}>
        <div className="grid gap-5 lg:grid-cols-3">
          {json("variables", variables === null)}
          {json("schema", schema === null)}
          {json("context", context === null)}
        </div>
      </Disclosure>
      <Field label={t("fields.note")}>
        <Input
          value={draft.note}
          maxLength={1000}
          onChange={(event) => set({ note: event.target.value })}
        />
      </Field>
      {failure && !confirming ? (
        <Notice tone="danger">{getApiErrorMessage(failure)}</Notice>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        {locked ? (
          <Button
            variant="primary"
            loading={pending("drafted")}
            onClick={() => mutation.mutate("drafted")}
          >
            {t("actions.change")}
          </Button>
        ) : (
          <Button
            type="submit"
            variant="primary"
            loading={pending("saved")}
            disabled={!dirty || !valid}
          >
            {t("actions.save")}
          </Button>
        )}
        {version.state === "draft" ? (
          <Button
            loading={pending("sent")}
            disabled={dirty}
            onClick={() => mutation.mutate("sent")}
          >
            {t("actions.send")}
          </Button>
        ) : null}
        {locked ? null : (
          <Button
            disabled={dirty}
            onClick={() => {
              mutation.reset();
              setConfirming("publish");
            }}
          >
            {t("actions.publish")}
          </Button>
        )}
        {locked && !version.is_active ? (
          <Button
            onClick={() => {
              mutation.reset();
              setConfirming("restore");
            }}
          >
            {t("actions.restore")}
          </Button>
        ) : null}
        <Button
          loading={preview.isPending}
          disabled={!valid}
          onClick={() => preview.mutate()}
        >
          {t("actions.preview")}
        </Button>
        {locked ? null : (
          <Button
            variant="ghost"
            loading={pending("drafted")}
            disabled={dirty}
            onClick={() => mutation.mutate("drafted")}
          >
            {t("actions.copy")}
          </Button>
        )}
        {dirty && !locked ? (
          <span className="text-app-ink-subtle text-sm">{t("saveFirst")}</span>
        ) : null}
      </div>
      {preview.data ? (
        <Dialog
          open
          onClose={() => preview.reset()}
          title={t("previewTitle")}
          description={t("previewHint")}
        >
          <pre
            dir="auto"
            tabIndex={0}
            className="app-focus font-mono text-[13px] break-words whitespace-pre-wrap"
          >
            {preview.data.rendered_prompt}
          </pre>
        </Dialog>
      ) : null}
      {confirming ? (
        <ConfirmDialog
          open
          destructive={false}
          title={t(`${confirming}Dialog.title`, { version: number })}
          description={t(`${confirming}Dialog.description`)}
          confirmLabel={t(`actions.${confirming}`)}
          pending={mutation.isPending}
          error={mutation.isError ? getApiErrorMessage(mutation.error) : null}
          onConfirm={() =>
            mutation.mutate(confirming === "publish" ? "published" : "restored")
          }
          onClose={() => setConfirming(null)}
        />
      ) : null}
    </form>
  );
}
