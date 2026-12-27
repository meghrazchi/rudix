"use client";

import { useId, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { useErrorText } from "@/components/evaluations/shared/use-error-text";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Textarea } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { importEvaluationCases } from "@/lib/api/evaluations";

/** The server refuses more text than this. */
const MAX_LENGTH = 500_000;

/** JSON starts with a bracket; everything else is read as CSV. */
export function formatOf(text: string): "json" | "csv" {
  return /^\s*[[{]/.test(text) ? "json" : "csv";
}

/** Adds questions from a file or pasted text, and says what was left out. */
export function ImportDialog({
  setId,
  onClose,
}: {
  setId: string;
  onClose: () => void;
}) {
  const t = useTranslations("evaluations.import");
  const ui = useTranslations("ui");
  const formId = useId();
  const client = useQueryClient();
  const errorText = useErrorText();
  const [data, setData] = useState("");
  const [skip, setSkip] = useState(true);
  const send = useMutation({
    mutationFn: () =>
      importEvaluationCases(setId, {
        format: formatOf(data),
        data,
        skip_duplicates: skip,
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["evaluations"] }),
  });
  const result = send.data;
  const tooLong = data.length > MAX_LENGTH;
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("title")}
      description={t("description")}
      footer={
        result ? (
          <Button variant="primary" onClick={onClose}>
            {t("done")}
          </Button>
        ) : (
          <>
            <Button onClick={onClose}>{ui("cancel")}</Button>
            <Button
              type="submit"
              form={formId}
              variant="primary"
              loading={send.isPending}
              disabled={!data.trim() || tooLong}
            >
              {t("start")}
            </Button>
          </>
        )
      }
    >
      {result ? (
        <Notice tone={result.validation_errors.length ? "warning" : "success"}>
          <p>{t("imported", { count: result.imported })}</p>
          {result.skipped_duplicates ? (
            <p>{t("skipped", { count: result.skipped_duplicates })}</p>
          ) : null}
          {result.validation_errors.length ? (
            <>
              <p>{t("wrong", { count: result.validation_errors.length })}</p>
              <ul className="mt-2 list-disc ps-5">
                {result.validation_errors.map((text, index) => (
                  <li key={index} dir="auto">
                    {text}
                  </li>
                ))}
              </ul>
            </>
          ) : null}
        </Notice>
      ) : (
        <form
          id={formId}
          className="space-y-5"
          onSubmit={(event) => {
            event.preventDefault();
            send.mutate();
          }}
        >
          <Field label={t("file")}>
            <Input
              type="file"
              accept=".csv,.json,text/csv,application/json"
              className="py-1"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) void file.text().then(setData);
              }}
            />
          </Field>
          <Field
            label={t("text")}
            hint={t("textHint")}
            error={tooLong ? t("tooLong") : null}
          >
            <Textarea
              rows={6}
              dir="ltr"
              value={data}
              onChange={(event) => setData(event.target.value)}
            />
          </Field>
          <Checkbox
            label={t("skipDuplicates")}
            checked={skip}
            onChange={(event) => setSkip(event.target.checked)}
          />
          {send.error ? (
            <p role="alert" className="text-app-danger">
              {errorText(send.error)}
            </p>
          ) : null}
        </form>
      )}
    </Dialog>
  );
}
