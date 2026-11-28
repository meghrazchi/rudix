"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { AdminQueryError } from "@/components/admin/bots/AdminQueryError";
import {
  CARD_CLASS,
  CARD_TITLE_CLASS,
  INPUT_CLASS,
  LABEL_CLASS,
} from "@/components/admin/bots/styles";
import { LoadingState } from "@/components/states/LoadingState";
import { previewEmailTemplate } from "@/lib/api/admin-email";
import { queryKeys } from "@/lib/api/query";

/**
 * Renders the server-rendered template inside a fully sandboxed iframe (`sandbox=""`, no
 * scripts, no same-origin) through `srcDoc`; the HTML never enters this document's DOM.
 */
export function TemplatePreview({ templates }: { templates: string[] }) {
  const t = useTranslations("adminEmail.preview");
  const [selected, setSelected] = useState<string>(templates[0] ?? "");
  const query = useQuery({
    queryKey: [...queryKeys.adminEmail.templates, "preview", selected],
    queryFn: () => previewEmailTemplate(selected),
    enabled: Boolean(selected),
  });

  return (
    <section className={CARD_CLASS} aria-labelledby="email-preview-title">
      <h2 id="email-preview-title" className={CARD_TITLE_CLASS}>
        {t("title")}
      </h2>
      <label className={`${LABEL_CLASS} mb-3 max-w-sm`}>
        {t("template")}
        <select
          className={INPUT_CLASS}
          value={selected}
          onChange={(event) => setSelected(event.target.value)}
        >
          {templates.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </label>
      {!selected ? (
        <p className="text-sm text-[#68647b]">{t("none")}</p>
      ) : query.isLoading ? (
        <LoadingState compact title={t("loading")} />
      ) : query.isError ? (
        <AdminQueryError
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      ) : query.data ? (
        <iframe
          title={t("frameTitle", { name: query.data.template_name })}
          sandbox=""
          referrerPolicy="no-referrer"
          srcDoc={query.data.html}
          className="h-[480px] w-full rounded-lg border border-[#d7d4e8] bg-white"
        />
      ) : null}
    </section>
  );
}
