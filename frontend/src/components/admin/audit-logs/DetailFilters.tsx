"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { ItemPicker } from "@/components/admin/access/ItemPicker";
import { PersonPicker } from "@/components/admin/access/PersonPicker";
import { trimToNull } from "@/components/admin/audit-logs/auditShared";
import { usePeople } from "@/components/admin/insights/use-people";
import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Disclosure } from "@/components/admin/kit/Section";
import type { PickerOption } from "@/components/admin/kit/SearchPicker";
import { Checkbox } from "@/components/ui/Checkbox";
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
  entity: "entity",
  resource_id: "resourceId",
  ip_address: "ipAddress",
  session_id: "sessionId",
  request_id: "requestId",
} as const satisfies Partial<Record<keyof AuditLogListQuery, string>>;
/** What the server calls everything nobody did by hand. */
const SYSTEM = "system";

/** The less common filters, with the values the address may hold. */
export const DETAIL_FILTERS = {
  actor: null,
  action: Object.keys(ACTIONS),
  severity: SEVERITIES,
  document_id: null,
  collection_id: null,
  entity: null,
  resource_id: null,
  ip_address: null,
  session_id: null,
  request_id: null,
} satisfies Partial<Record<keyof AuditLogListQuery, readonly string[] | null>>;

type FilterKey = keyof typeof DETAIL_FILTERS;
export type DetailFilterValues = Partial<Record<FilterKey, string>>;
export const NO_DETAILS = Object.fromEntries(
  Object.keys(DETAIL_FILTERS).map((key) => [key, null]),
) as Record<FilterKey, null>;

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
  const { nameOf } = usePeople();
  const [draft, setDraft] = useState(values);
  // Names of what was picked here; a reopened filter knows only the ID.
  const [names, setNames] = useState<Record<string, PickerOption>>({});
  const set = (key: FilterKey, value: string | undefined) =>
    setDraft((current) => ({ ...current, [key]: value }));
  const bind = (key: FilterKey) => ({
    value: draft[key] ?? "",
    onChange: (event: { target: { value: string } }) =>
      set(key, event.target.value),
  });
  const picked = (key: FilterKey, name: (id: string) => string) => {
    const id = draft[key];
    return {
      value: id ? (names[id] ?? { id, name: name(id) }) : null,
      onSelect: (option: PickerOption | null) => {
        if (option) setNames((known) => ({ ...known, [option.id]: option }));
        set(key, option?.id);
      },
    };
  };
  const bySystem = draft.actor === SYSTEM;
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
      {bySystem ? null : <PersonPicker {...picked("actor", nameOf)} />}
      <Checkbox
        label={t("systemOnly")}
        checked={bySystem}
        onChange={(event) =>
          set("actor", event.target.checked ? SYSTEM : undefined)
        }
      />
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
      <ItemPicker
        kind="document"
        label={t("document")}
        {...picked("document_id", String)}
      />
      <ItemPicker
        kind="collection"
        label={t("collection")}
        {...picked("collection_id", String)}
      />
      <Disclosure
        label={t("exactValues")}
        defaultOpen={Object.keys(TEXT_FILTERS).some(
          (key) => values[key as FilterKey],
        )}
      >
        <div className="space-y-5">
          {(Object.keys(TEXT_FILTERS) as (keyof typeof TEXT_FILTERS)[]).map(
            (key) => (
              <Field key={key} label={t(TEXT_FILTERS[key])}>
                <Input {...bind(key)} dir="ltr" />
              </Field>
            ),
          )}
        </div>
      </Disclosure>
    </FormDrawer>
  );
}
