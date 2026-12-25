"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { When } from "@/components/admin/kit/When";
import { PromptDetail } from "@/components/settings/prompts/PromptDetail";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import type { TableColumn } from "@/components/ui/table/types";
import { listPromptTemplates } from "@/lib/api/prompt-templates";
import { queryKeys } from "@/lib/api/query";
import type {
  PromptTemplate,
  PromptTemplateKey,
} from "@/lib/schemas/prompt-templates";
import { useAuthSession } from "@/lib/use-auth-session";

const templateId = (template: PromptTemplate) => template.prompt_template_id;

/** Instructions the models receive, each with its versions. */
export function PromptTemplatesSection() {
  const { state } = useAuthSession();
  const role = state.session?.role;
  if (role !== "owner" && role !== "admin") return <ForbiddenState />;
  return <Prompts />;
}

function Prompts() {
  const t = useTranslations("adminPrompts");
  const [open, setOpen] = useState<PromptTemplateKey | null>(null);
  const query = useQuery({
    queryKey: queryKeys.promptTemplates.list(),
    queryFn: () => listPromptTemplates(),
  });
  const columns = useMemo<TableColumn<PromptTemplate>[]>(
    () => [
      {
        id: "name",
        header: t("columns.name"),
        cell: (template) => (
          <>
            <span className="block">{t(`keys.${template.template_key}`)}</span>
            {template.description ? (
              <span className="text-app-ink-subtle line-clamp-2 text-[13px] font-normal">
                {template.description}
              </span>
            ) : null}
          </>
        ),
      },
      {
        id: "active",
        header: t("columns.active"),
        cell: (template) => template.active_version_number ?? t("columns.none"),
        align: "end",
      },
      {
        id: "published",
        header: t("columns.published"),
        cell: (template) => (
          <When
            value={template.active_published_at}
            empty={t("columns.never")}
          />
        ),
      },
      {
        id: "tests",
        header: t("columns.tests"),
        cell: (template) => template.eval_run_count,
        align: "end",
      },
    ],
    [t],
  );
  if (open) {
    return (
      <TabPage>
        <PromptDetail templateKey={open} onBack={() => setOpen(null)} />
      </TabPage>
    );
  }
  return (
    <TabPage description={t("explain")}>
      <AdminTable
        label={t("label")}
        columns={columns}
        rows={query.data?.items ?? []}
        rowId={templateId}
        rowLabel={(template) => t(`keys.${template.template_key}`)}
        onRowOpen={(template) => setOpen(template.template_key)}
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("empty")}
      />
    </TabPage>
  );
}
