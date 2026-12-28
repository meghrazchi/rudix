"use client";

import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { fromInput, toInput } from "@/components/admin/quotas/quota-values";
import { useQuotaLabels } from "@/components/admin/quotas/use-quota-labels";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Drawer } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  RESET_WINDOWS,
  updateQuotaPolicy,
  type QuotaUsageItem,
  type ResetWindow,
  type UpdateOrgQuotaPolicyRequest,
} from "@/lib/api/quotas";

const FORM_ID = "limit-form";

/** Changes one limit: when to warn, when to stop, when it starts again. */
export function LimitDrawer({
  item,
  onClose,
}: {
  item: QuotaUsageItem;
  onClose: () => void;
}) {
  const t = useTranslations("adminQuotas");
  const { nameOf, amount } = useQuotaLabels();
  const queryClient = useQueryClient();
  const type = item.quota_type;
  const [warn, setWarn] = useState(toInput(type, item.soft_limit));
  const [stop, setStop] = useState(toInput(type, item.hard_limit));
  const [reset, setReset] = useState(item.reset_window);
  const [note, setNote] = useState("");
  const save = useMutation({
    mutationFn: () =>
      updateQuotaPolicy({
        [type]: {
          // An untouched storage value must not change by rounding.
          soft_limit:
            warn === toInput(type, item.soft_limit)
              ? item.soft_limit
              : fromInput(type, warn),
          hard_limit:
            stop === toInput(type, item.hard_limit)
              ? item.hard_limit
              : fromInput(type, stop),
          reset_window: reset as ResetWindow,
        },
        change_note: note.trim() || null,
      } as UpdateOrgQuotaPolicyRequest),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.quotas.all });
      onClose();
    },
  });
  const wrongOrder =
    warn !== "" && stop !== "" && Number(warn) > Number(stop)
      ? t("edit.wrongOrder")
      : null;
  const step = type === "storage_bytes" ? "0.01" : "1";

  return (
    <Drawer
      open
      onClose={onClose}
      title={nameOf(type)}
      description={t("edit.used", { amount: amount(type, item.current_value) })}
      footer={
        <>
          <Button onClick={onClose}>{t("actions.cancel")}</Button>
          <Button
            type="submit"
            form={FORM_ID}
            variant="primary"
            loading={save.isPending}
            disabled={wrongOrder !== null}
          >
            {t("actions.save")}
          </Button>
        </>
      }
    >
      <form
        id={FORM_ID}
        className="space-y-5"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <Field
          label={t(type === "storage_bytes" ? "edit.warnGb" : "edit.warn")}
          hint={t("edit.warnHint")}
          error={wrongOrder}
        >
          <Input
            type="number"
            min={0}
            step={step}
            value={warn}
            onChange={(event) => setWarn(event.target.value)}
          />
        </Field>
        <Field
          label={t(type === "storage_bytes" ? "edit.stopGb" : "edit.stop")}
          hint={t("edit.stopHint")}
        >
          <Input
            type="number"
            min={0}
            step={step}
            value={stop}
            onChange={(event) => setStop(event.target.value)}
          />
        </Field>
        <Field label={t("fields.resetWindow")}>
          <Select
            value={reset}
            onChange={(event) => setReset(event.target.value)}
          >
            {RESET_WINDOWS.map((window) => (
              <option key={window} value={window}>
                {t(`resetWindows.${window}`)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("edit.changeNoteOptional")}>
          <Input
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
        </Field>
        {save.error ? (
          <p role="alert" className="text-app-danger text-sm">
            {getApiErrorMessage(save.error)}
          </p>
        ) : null}
      </form>
    </Drawer>
  );
}
