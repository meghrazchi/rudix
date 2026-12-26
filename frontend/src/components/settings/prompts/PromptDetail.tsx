"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { When } from "@/components/admin/kit/When";
import { wordFor } from "@/components/admin/kit/words";
import {
  PromptEditor,
  type PromptChange,
} from "@/components/settings/prompts/PromptEditor";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import {
  getPromptTemplate,
  listPromptTemplateEvalResults,
} from "@/lib/api/prompt-templates";
import { queryKeys } from "@/lib/api/query";
import type { PromptTemplateKey } from "@/lib/schemas/prompt-templates";

const RUN_STATES = ["queued", "running", "completed", "failed", "cancelled"];

/** One instruction: choose a version, read or change it, see its tests. */
export function PromptDetail({
  templateKey,
  onBack,
}: {
  templateKey: PromptTemplateKey;
  onBack: () => void;
}) {
  const t = useTranslations("adminPrompts");
  const queryClient = useQueryClient();
  const [chosen, setChosen] = useState<number | null>(null);
  const [change, setChange] = useState<PromptChange | null>(null);
  const query = useQuery({
    queryKey: queryKeys.promptTemplates.detail(templateKey),
    queryFn: () => getPromptTemplate(templateKey),
  });
  const versions = query.data?.versions.items ?? [];
  const version =
    versions.find((item) => item.version_number === chosen) ??
    query.data?.active_version ??
    versions[0];

  return (
    <div className="space-y-6">
      <Button
        variant="ghost"
        size="sm"
        icon={
          <ArrowLeft aria-hidden="true" className="h-4 w-4 rtl:rotate-180" />
        }
        onClick={onBack}
      >
        {t("back")}
      </Button>
      <SectionState
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        isEmpty={!version}
        emptyTitle={t("noVersions")}
      >
        <Section
          title={t(`keys.${templateKey}`)}
          description={query.data?.template.description}
          actions={
            <Field label={t("version")} hideLabel>
              <Select
                value={version?.version_number}
                onChange={(event) => {
                  setChosen(Number(event.target.value));
                  setChange(null);
                }}
              >
                {versions.map((item) => (
                  <option key={item.version_id} value={item.version_number}>
                    {t("versionOption", {
                      version: item.version_number,
                      state: t(
                        item.is_active
                          ? "states.active"
                          : `states.${item.state}`,
                      ),
                    })}
                  </option>
                ))}
              </Select>
            </Field>
          }
        >
          {version ? (
            <div className="space-y-6">
              <p className="text-app-ink-muted text-sm">
                {t(
                  version.state === "published"
                    ? "publishedWhen"
                    : "createdWhen",
                )}{" "}
                <When value={version.published_at ?? version.created_at} />
              </p>
              {change ? (
                <Notice tone="success" onDismiss={() => setChange(null)}>
                  {t(`changes.${change}`)}
                </Notice>
              ) : null}
              <PromptEditor
                key={`${version.version_id}:${version.updated_at}`}
                version={version}
                onChanged={(kind, next) => {
                  setChange(kind);
                  setChosen(next);
                  void queryClient.invalidateQueries({
                    queryKey: queryKeys.promptTemplates.all,
                  });
                }}
              />
              <PromptTests
                templateKey={templateKey}
                version={version.version_number}
              />
            </div>
          ) : null}
        </Section>
      </SectionState>
    </div>
  );
}

function PromptTests({
  templateKey,
  version,
}: {
  templateKey: PromptTemplateKey;
  version: number;
}) {
  const t = useTranslations("adminPrompts");
  const query = useQuery({
    queryKey: queryKeys.promptTemplates.evalResults(templateKey, version),
    queryFn: () => listPromptTemplateEvalResults(templateKey, version),
  });
  const runs = query.data?.items ?? [];
  const score = (summary: Record<string, unknown> | null) => {
    const value = summary?.overall_score ?? summary?.answer_relevance_score;
    return typeof value === "number"
      ? t("tests.score", { score: value.toFixed(2) })
      : t("tests.noScore");
  };
  return (
    <Section title={t("tests.title")}>
      <SectionState
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        isEmpty={runs.length === 0}
        emptyTitle={t("tests.empty")}
      >
        <ul className="divide-app-border divide-y text-sm">
          {runs.map((run) => (
            <li
              key={run.evaluation_run_id}
              className="flex flex-wrap justify-between gap-x-6 gap-y-1 py-3"
            >
              <span className="text-app-ink min-w-0 break-words">
                {run.run_name ?? t("tests.unnamed")}
              </span>
              <span className="text-app-ink-muted">
                {wordFor(RUN_STATES, run.status, (state) =>
                  t(`tests.states.${state}`),
                )}
                , {score(run.summary)}, <When value={run.created_at} />
              </span>
            </li>
          ))}
        </ul>
      </SectionState>
    </Section>
  );
}
