"use client";

import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { usePeople } from "@/components/admin/insights/use-people";
import { fromInput } from "@/components/admin/quotas/quota-values";
import { useQuotaLabels } from "@/components/admin/quotas/use-quota-labels";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import { QUOTA_TYPES, createQuotaOverride } from "@/lib/api/quotas";

const FORM_ID = "limit-exception";

/** A new exception, for everyone or for one person. */
export function ExceptionDialog({ onClose }: { onClose: () => void }) {
  const t = useTranslations("adminQuotas");
  const { people } = usePeople();
  const { nameOf } = useQuotaLabels();
  const queryClient = useQueryClient();
  const [type, setType] = useState<string>("uploads");
  const create = useMutation({
    mutationFn: (form: FormData) => {
      const text = (name: string) => String(form.get(name)).trim();
      return createQuotaOverride({
        quota_type: type,
        target_user_id: text("person") || null,
        hard_limit_override: fromInput(type, text("limit")),
        reason: text("reason"),
        // The field holds the local time of the person who fills it in.
        expires_at: text("until")
          ? new Date(text("until")).toISOString()
          : null,
      });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.quotas.all });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("override.title")}
      footer={
        <>
          <Button onClick={onClose}>{t("actions.cancel")}</Button>
          <Button
            type="submit"
            form={FORM_ID}
            variant="primary"
            loading={create.isPending}
          >
            {t("actions.createOverride")}
          </Button>
        </>
      }
    >
      <form
        id={FORM_ID}
        className="space-y-4"
        onSubmit={(event: FormEvent<HTMLFormElement>) => {
          event.preventDefault();
          create.mutate(new FormData(event.currentTarget));
        }}
      >
        <Field label={t("fields.quotaType")}>
          <Select
            value={type}
            onChange={(event) => setType(event.target.value)}
          >
            {QUOTA_TYPES.map((value) => (
              <option key={value} value={value}>
                {nameOf(value)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("fields.target")}>
          <Select name="person" defaultValue="">
            <option value="">{t("values.orgWide")}</option>
            {people.map(({ id, name }) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label={t(type === "storage_bytes" ? "edit.stopGb" : "edit.stop")}
          hint={t("override.limitHint")}
        >
          <Input
            name="limit"
            type="number"
            min={0}
            step={type === "storage_bytes" ? "0.01" : "1"}
          />
        </Field>
        <Field label={t("fields.reason")} required>
          <Input name="reason" required />
        </Field>
        <Field label={t("override.expiresOptional")}>
          <Input name="until" type="datetime-local" />
        </Field>
        {create.error ? (
          <p role="alert" className="text-app-danger text-sm">
            {getApiErrorMessage(create.error)}
          </p>
        ) : null}
      </form>
    </Dialog>
  );
}
