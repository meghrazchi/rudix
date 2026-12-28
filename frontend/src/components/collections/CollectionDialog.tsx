"use client";

import { useId, useState } from "react";

import { useTranslations } from "next-intl";

import type {
  CollectionAccessPolicy,
  DynamicRuleSet,
} from "@/lib/api/collections";
import { DynamicRuleBuilder } from "@/components/collections/DynamicRuleBuilder";

import { accessPolicyDescription } from "@/components/collections/collection-format";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";

// ── Collection form dialog ───────────────────────────────────────────────────

export type CollectionFormState = {
  name: string;
  description: string;
  access_policy: CollectionAccessPolicy;
  is_dynamic: boolean;
  rule_schema: DynamicRuleSet;
};

export const DEFAULT_FORM: CollectionFormState = {
  name: "",
  description: "",
  access_policy: "org_wide",
  is_dynamic: false,
  rule_schema: {
    logic: "and",
    conditions: [{ field: "file_type", operator: "eq", value: "pdf" }],
  },
};

export function CollectionDialog({
  title,
  initial,
  saving,
  saveError,
  onSave,
  onClose,
}: {
  title: string;
  initial: CollectionFormState;
  saving: boolean;
  saveError: string | null;
  onSave: (form: CollectionFormState) => void;
  onClose: () => void;
}) {
  const tc = useTranslations("collections.page");
  const [form, setForm] = useState<CollectionFormState>(initial);
  const [nameError, setNameError] = useState<string | null>(null);
  const formId = useId();

  function handleSubmit(event: React.SyntheticEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = form.name.trim();
    const error = !name
      ? tc("errorNameRequired")
      : name.length > 120
        ? tc("errorNameTooLong")
        : null;
    setNameError(error);
    if (error === null) onSave(form);
  }

  return (
    <Dialog
      open
      title={title}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{tc("cancel")}</Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            disabled={saving}
          >
            {saving ? tc("saving") : tc("save")}
          </Button>
        </>
      }
    >
      <form id={formId} noValidate onSubmit={handleSubmit}>
        <div className="space-y-4">
          <Field required label={tc("fieldNameLabel")} error={nameError}>
            <Input
              data-overlay-autofocus="true"
              value={form.name}
              onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
              maxLength={120}
              placeholder={tc("fieldNamePlaceholder")}
            />
          </Field>
          <Field label={tc("fieldDescLabel")}>
            <Textarea
              value={form.description}
              onChange={(e) =>
                setForm((p) => ({ ...p, description: e.target.value }))
              }
              rows={3}
              maxLength={500}
              placeholder={tc("fieldDescPlaceholder")}
            />
          </Field>
          <Field
            label={tc("fieldAccessPolicyLabel")}
            hint={accessPolicyDescription(form.access_policy, tc)}
          >
            <Select
              value={form.access_policy}
              onChange={(e) =>
                setForm((p) => ({
                  ...p,
                  access_policy: e.target.value as CollectionAccessPolicy,
                }))
              }
            >
              <option value="org_wide">{tc("policyOptOrgWide")}</option>
              <option value="admin_only">{tc("policyLabelAdminOnly")}</option>
              <option value="selected_roles">
                {tc("policyLabelSelectedRoles")}
              </option>
              <option value="selected_members">
                {tc("policyLabelSelectedMembers")}
              </option>
            </Select>
          </Field>
          <Checkbox
            label={tc("dynamicToggle")}
            description={tc("dynamicToggleHint")}
            checked={form.is_dynamic}
            onChange={(e) =>
              setForm((p) => ({ ...p, is_dynamic: e.target.checked }))
            }
          />
          {form.is_dynamic ? (
            <DynamicRuleBuilder
              collectionId={null}
              value={form.rule_schema}
              onChange={(next) => setForm((p) => ({ ...p, rule_schema: next }))}
            />
          ) : null}
          {saveError ? (
            <p role="alert" className="text-app-danger">
              {saveError}
            </p>
          ) : null}
        </div>
      </form>
    </Dialog>
  );
}
