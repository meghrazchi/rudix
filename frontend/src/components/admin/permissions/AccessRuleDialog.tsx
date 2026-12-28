"use client";

import { useId, useState, type FormEvent } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ItemPicker, canPick } from "@/components/admin/access/ItemPicker";
import { PersonPicker } from "@/components/admin/access/PersonPicker";
import type { PickerOption } from "@/components/admin/kit/SearchPicker";
import {
  RULE_ACTIONS,
  useAccessWords,
} from "@/components/admin/permissions/permissionsShared";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  createResourceDeny,
  createResourceGrant,
  getRoleMatrix,
} from "@/lib/api/permissions";
import { queryKeys } from "@/lib/api/query";

const PRINCIPALS = ["user", "role"] as const;

/** Adds one rule that allows or denies an action on a resource. */
export function AccessRuleDialog({
  kind,
  onClose,
  onSaved,
}: {
  kind: "grant" | "deny";
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("adminPermissions");
  const { resourceName, actionName } = useAccessWords();
  const formId = useId();
  const [form, setForm] = useState({
    principalType: "user",
    principalValue: "",
    resourceType: "",
    action: "read_only",
    reason: "",
  });
  const [person, setPerson] = useState<PickerOption | null>(null);
  const [item, setItem] = useState<PickerOption | null>(null);
  const roles = useQuery({
    queryKey: queryKeys.adminPermissions.roleMatrix,
    queryFn: getRoleMatrix,
    enabled: form.principalType === "role",
  });
  const principal =
    form.principalType === "user" ? (person?.id ?? "") : form.principalValue;
  const set = (key: keyof typeof form) => (value: string) =>
    setForm((current) => ({ ...current, [key]: value }));
  const actions = RULE_ACTIONS[kind][form.resourceType] ?? ["read_only"];

  const createMutation = useMutation({
    mutationFn: () => {
      const request = {
        principal_type: form.principalType,
        principal_value: principal,
        resource_type: form.resourceType,
        resource_id: item?.id ?? null,
        action: form.action,
        reason: form.reason.trim() || null,
      };
      return kind === "grant"
        ? createResourceGrant(request)
        : createResourceDeny(request);
    },
    onSuccess: onSaved,
  });
  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    createMutation.mutate();
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={t(`rules.${kind}.formTitle`)}
      description={t(`rules.${kind}.description`)}
      footer={
        <>
          <Button onClick={onClose} disabled={createMutation.isPending}>
            {t("cancel")}
          </Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={createMutation.isPending}
            disabled={!principal || !form.resourceType}
          >
            {t(`rules.${kind}.add`)}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={handleSubmit} className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t("rules.who")}>
            <Select
              data-overlay-autofocus="true"
              value={form.principalType}
              onChange={(event) => {
                set("principalType")(event.target.value);
                set("principalValue")("");
              }}
            >
              {PRINCIPALS.map((type) => (
                <option key={type} value={type}>
                  {t(`principals.${type}`)}
                </option>
              ))}
            </Select>
          </Field>
          {form.principalType === "user" ? (
            <PersonPicker required value={person} onSelect={setPerson} />
          ) : (
            <Field label={t("principals.role")} required>
              <Select
                value={form.principalValue}
                onChange={(event) => set("principalValue")(event.target.value)}
              >
                <option value="">{t("select")}</option>
                {roles.data?.roles.map((role) => (
                  <option key={role.role} value={role.role}>
                    {role.label}
                  </option>
                ))}
              </Select>
            </Field>
          )}
          <Field label={t("rules.what")} required>
            <Select
              value={form.resourceType}
              onChange={(event) => {
                const resourceType = event.target.value;
                setForm((current) => ({
                  ...current,
                  resourceType,
                  action: "read_only",
                }));
                setItem(null);
              }}
            >
              <option value="">{t("select")}</option>
              {Object.keys(RULE_ACTIONS[kind]).map((type) => (
                <option key={type} value={type}>
                  {resourceName(type)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t("columns.action")}>
            <Select
              value={form.action}
              onChange={(event) => set("action")(event.target.value)}
            >
              {actions.map((action) => (
                <option key={action} value={action}>
                  {actionName(action)}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        {canPick(form.resourceType) ? (
          <ItemPicker
            kind={form.resourceType}
            label={t("rules.item")}
            hint={t("rules.idHint")}
            value={item}
            onSelect={setItem}
          />
        ) : null}
        <Field label={t("columns.reason")}>
          <Input
            value={form.reason}
            onChange={(event) => set("reason")(event.target.value)}
            maxLength={1024}
            placeholder={t("access.reasonPlaceholder")}
          />
        </Field>
        {createMutation.isError ? (
          <p role="alert" className="text-app-danger">
            {getApiErrorMessage(createMutation.error)}
          </p>
        ) : null}
      </form>
    </Dialog>
  );
}
