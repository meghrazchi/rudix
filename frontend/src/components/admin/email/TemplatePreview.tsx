"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";

import { useEmailLabels } from "@/components/admin/email/email-labels";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import {
  previewEmailTemplate,
  type EmailLanguage,
} from "@/lib/api/admin-email";
import { queryKeys } from "@/lib/api/query";
import { LANGUAGE_OPTIONS } from "@/lib/schemas/settings";

/**
 * Renders the server-rendered template inside a fully sandboxed iframe (`sandbox=""`, no
 * scripts, no same-origin) through `srcDoc`; the HTML never enters this document's DOM.
 */
export function TemplatePreview({
  templates,
}: {
  templates: readonly string[];
}) {
  const t = useTranslations("adminEmail.preview");
  const { templateLabel } = useEmailLabels();
  const [selected, setSelected] = useState(templates[0]);
  const [language, setLanguage] = useState(useLocale() as EmailLanguage);
  const preview = useQuery({
    queryKey: [
      ...queryKeys.adminEmail.templates,
      "preview",
      selected,
      language,
    ],
    queryFn: () => previewEmailTemplate(selected, language),
  });
  return (
    <div className="space-y-4">
      <div className="grid max-w-xl gap-4 sm:grid-cols-2">
        <Field label={t("template")}>
          <Select
            value={selected}
            onChange={(event) => setSelected(event.target.value)}
          >
            {templates.map((name) => (
              <option key={name} value={name}>
                {templateLabel(name)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("language")}>
          <Select
            value={language}
            onChange={(event) =>
              setLanguage(event.target.value as EmailLanguage)
            }
          >
            {LANGUAGE_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <SectionState
        isLoading={preview.isPending}
        error={preview.error}
        onRetry={() => void preview.refetch()}
      >
        {preview.data ? (
          <iframe
            title={t("frameTitle", {
              name: templateLabel(preview.data.template_name),
            })}
            sandbox=""
            referrerPolicy="no-referrer"
            srcDoc={preview.data.html}
            className="border-app-border h-[560px] w-full rounded-lg border"
          />
        ) : null}
      </SectionState>
    </div>
  );
}
