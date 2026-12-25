"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { useEmailLabels } from "@/components/admin/email/email-labels";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import { previewEmailTemplate } from "@/lib/api/admin-email";
import { queryKeys } from "@/lib/api/query";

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
  const preview = useQuery({
    queryKey: [...queryKeys.adminEmail.templates, "preview", selected],
    queryFn: () => previewEmailTemplate(selected),
  });
  return (
    <div className="space-y-4">
      <div className="max-w-xs">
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
