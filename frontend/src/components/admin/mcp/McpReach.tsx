"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { CollectionPicker } from "@/components/admin/bots/CollectionPicker";
import { NotAppliedNotice } from "@/components/admin/kit/Notice";
import type { McpAccess } from "@/components/admin/mcp/mcp-access";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Textarea } from "@/components/ui/Input";

const EXAMPLES = { resources: "rag://documents/*", prompts: "summarize" };

/** Limits outside apps to some resources, prompts or collections. */
export function McpReach({
  access,
  onChange,
}: {
  access: McpAccess;
  onChange: (change: Partial<McpAccess>) => void;
}) {
  const t = useTranslations("adminMcp.reach");
  const choice = (
    name: "resources" | "prompts" | "collections",
    empty: string | string[],
    count: number,
    details: ReactNode,
  ) => (
    <div className="space-y-3">
      <Checkbox
        label={t(`${name}.all`)}
        checked={access[name] === null}
        onChange={(event) =>
          onChange({ [name]: event.target.checked ? null : empty })
        }
      />
      {access[name] === null ? null : (
        <div className="space-y-3 ps-6">
          {details}
          {count === 0 ? (
            <p className="text-app-warning text-sm">{t("nothing")}</p>
          ) : null}
        </div>
      )}
    </div>
  );
  const lines = (name: "resources" | "prompts") => {
    const value = access[name] ?? "";
    return choice(
      name,
      "",
      value.trim().length,
      <Field label={t(`${name}.label`)} hint={t(`${name}.hint`)}>
        <Textarea
          rows={3}
          dir="ltr"
          placeholder={EXAMPLES[name]}
          value={value}
          onChange={(event) => onChange({ [name]: event.target.value })}
        />
      </Field>,
    );
  };
  const collections = access.collections ?? [];
  return (
    <div className="space-y-5">
      {choice(
        "collections",
        [],
        collections.length,
        <>
          <NotAppliedNotice />
          <p className="text-app-ink-muted text-sm">
            {t("collections.chosen", { count: collections.length })}
          </p>
          <CollectionPicker
            selectedIds={collections}
            onChange={(ids) => onChange({ collections: ids })}
          />
        </>,
      )}
      {lines("resources")}
      {lines("prompts")}
    </div>
  );
}
