"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Textarea } from "@/components/ui/Input";
import {
  DEFAULT_WORKSPACE_EXPORT_SECTIONS,
  type WorkspaceExportSection,
} from "@/lib/api/workspace-portability";

const MAX_ROWS = 10_000;
const DEFAULT_ROWS = 5_000;

export function SettingsExportForm({
  pending,
  error,
  onSubmit,
  onClose,
}: {
  pending: boolean;
  error: string | null;
  onSubmit: (sections: WorkspaceExportSection[], maxRows: number) => void;
  onClose: () => void;
}) {
  const t = useTranslations("adminPortability");
  const [sections, setSections] = useState<WorkspaceExportSection[]>(
    DEFAULT_WORKSPACE_EXPORT_SECTIONS,
  );
  const [rows, setRows] = useState(String(DEFAULT_ROWS));
  const count = Number(rows);
  const isCountValid =
    Number.isInteger(count) && count >= 1 && count <= MAX_ROWS;
  return (
    <FormDrawer
      title={t("export.title")}
      submitLabel={t("actions.createExport")}
      canSubmit={sections.length > 0 && isCountValid}
      pending={pending}
      error={error}
      onSubmit={() => onSubmit(sections, count)}
      onClose={onClose}
    >
      <p className="text-app-ink-muted">{t("export.description")}</p>
      <fieldset className="space-y-3">
        <legend className="text-app-ink mb-3 font-medium">
          {t("fields.sections")}
        </legend>
        {DEFAULT_WORKSPACE_EXPORT_SECTIONS.map((section) => (
          <Checkbox
            key={section}
            label={t(`sections.${section}`)}
            checked={sections.includes(section)}
            onChange={() =>
              setSections((current) =>
                current.includes(section)
                  ? current.filter((item) => item !== section)
                  : [...current, section],
              )
            }
          />
        ))}
      </fieldset>
      {sections.length === 0 ? (
        <p role="alert" className="text-app-danger">
          {t("validation.selectSection")}
        </p>
      ) : null}
      <Field
        label={t("export.maxRows")}
        error={
          isCountValid ? null : t("validation.rowLimit", { max: MAX_ROWS })
        }
      >
        <Input
          inputMode="numeric"
          value={rows}
          onChange={(event) => setRows(event.target.value)}
        />
      </Field>
    </FormDrawer>
  );
}

/** The parsed file, or null when it is not a JSON object. */
function parseArtifact(text: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(text);
    return typeof parsed === "object" &&
      parsed !== null &&
      !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

export function SettingsImportForm({
  pending,
  error,
  onSubmit,
  onClose,
}: {
  pending: boolean;
  error: string | null;
  onSubmit: (artifact: Record<string, unknown>, apply: boolean) => void;
  onClose: () => void;
}) {
  const t = useTranslations("adminPortability");
  const [text, setText] = useState("");
  const [apply, setApply] = useState(false);
  const [isInvalid, setIsInvalid] = useState(false);
  return (
    <FormDrawer
      title={t("import.title")}
      submitLabel={t(apply ? "actions.applyImport" : "actions.validateImport")}
      canSubmit={text.trim().length > 0}
      pending={pending}
      error={error}
      onSubmit={() => {
        const artifact = parseArtifact(text);
        setIsInvalid(artifact === null);
        if (artifact) onSubmit(artifact, apply);
      }}
      onClose={onClose}
    >
      <Field
        label={t("import.content")}
        hint={t("import.description")}
        error={isInvalid ? t("validation.invalidJson") : null}
      >
        <Textarea
          dir="ltr"
          rows={12}
          spellCheck={false}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
      </Field>
      <Checkbox
        label={t("import.applyRecords")}
        description={t("import.applyHint")}
        checked={apply}
        onChange={(event) => setApply(event.target.checked)}
      />
    </FormDrawer>
  );
}
