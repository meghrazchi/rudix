"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { trimToNull } from "@/components/admin/audit-logs/auditShared";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import type { AuditLogListQuery } from "@/lib/api/admin-usage";

const ACTIONS = {
  "auth.login.succeeded": "login",
  "document.upload.accepted": "upload",
  "collection.policy.updated": "policyChange",
  "chat.query.completed": "chatQuery",
} as const;
const SEVERITIES = ["info", "warning", "critical"] as const;
/** Exact values, for people who follow a trail. */
const TEXT_FILTERS = {
  actor: "actor",
  entity: "entity",
  resource_id: "resourceId",
  document_id: "documentId",
  collection_id: "collectionId",
  ip_address: "ipAddress",
  session_id: "sessionId",
  request_id: "requestId",
  organization_id: "organization",
} as const satisfies Partial<Record<keyof AuditLogListQuery, string>>;

type FilterKey = keyof typeof TEXT_FILTERS | "action" | "severity";
export type DetailFilterValues = Partial<Record<FilterKey, string>>;

/** Less common filters, applied together. */
export function DetailFilters({
  values,
  onApply,
  onClose,
}: {
  values: DetailFilterValues;
  onApply: (values: DetailFilterValues) => void;
  onClose: () => void;
}) {
  const t = useTranslations("adminAuditLogs");
  const [draft, setDraft] = useState(values);
  const bind = (key: FilterKey) => ({
    value: draft[key] ?? "",
    onChange: (event: { target: { value: string } }) =>
      setDraft((current) => ({ ...current, [key]: event.target.value })),
  });
  return (
    <FormDrawer
      title={t("moreFilters")}
      submitLabel={t("applyFilters")}
      canSubmit
      pending={false}
      error={null}
      onClose={onClose}
      onSubmit={() =>
        onApply(
          Object.fromEntries(
            Object.entries(draft)
              .map(([key, value]) => [key, trimToNull(value)])
              .filter(([, value]) => value !== null),
          ) as DetailFilterValues,
        )
      }
    >
      <Field label={t("actionType")}>
        <Select {...bind("action")}>
          <option value="">{t("allActions")}</option>
          {Object.entries(ACTIONS).map(([action, label]) => (
            <option key={action} value={action}>
              {t(label)}
            </option>
          ))}
        </Select>
      </Field>
      <Field label={t("severity")}>
        <Select {...bind("severity")}>
          <option value="">{t("allLevels")}</option>
          {SEVERITIES.map((severity) => (
            <option key={severity} value={severity}>
              {t(severity)}
            </option>
          ))}
        </Select>
      </Field>
      {(Object.keys(TEXT_FILTERS) as (keyof typeof TEXT_FILTERS)[]).map(
        (key) => (
          <Field key={key} label={t(TEXT_FILTERS[key])}>
            <Input {...bind(key)} dir="ltr" />
          </Field>
        ),
      )}
    </FormDrawer>
  );
}
