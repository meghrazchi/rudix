"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { PlainTable } from "@/components/evaluations/shared/PlainTable";
import { Notice } from "@/components/admin/kit/Notice";
import { When } from "@/components/admin/kit/When";
import { LANGUAGES } from "@/components/evaluations/set-detail/question-form";
import { useEvaluationAccess } from "@/components/evaluations/shared/access";
import { LazyDisclosure } from "@/components/evaluations/shared/LazyDisclosure";
import { SectionState } from "@/components/ui/SectionState";
import {
  getLanguageCoverage,
  listDatasetVersions,
  validateEvaluationDataset,
} from "@/lib/api/evaluations";
import { queryKeys } from "@/lib/api/query";

/** What is wrong with the questions, the languages and the published versions. */
export function SetHealth({ setId }: { setId: string }) {
  const t = useTranslations("evaluations.health");
  const { canEdit } = useEvaluationAccess();
  const issues = useQuery({
    queryKey: queryKeys.evaluations.setValidation(setId),
    queryFn: () => validateEvaluationDataset(setId),
    // The server checks questions only for people who may change them.
    enabled: canEdit,
  });
  const found = issues.data;
  return (
    <div>
      {issues.isError ? (
        <p className="text-app-ink-muted mb-6 text-sm">{t("notChecked")}</p>
      ) : null}
      {found?.issues.length ? (
        <div className="mb-6">
          <Notice tone="warning">
            <p>{t("issues", { count: found.issue_count })}</p>
            <details className="mt-2">
              <summary className="app-focus text-app-accent cursor-pointer rounded font-medium">
                {t("show")}
              </summary>
              <ul className="mt-2 space-y-1">
                {found.issues.map((issue, index) => (
                  <li key={index}>
                    {t(`types.${issue.issue_type}`)}
                    {issue.question_preview ? (
                      <bdi className="text-app-ink-muted">
                        {" "}
                        {issue.question_preview}
                      </bdi>
                    ) : null}
                  </li>
                ))}
              </ul>
            </details>
          </Notice>
        </div>
      ) : null}
      <LazyDisclosure label={t("languages")}>
        <Languages setId={setId} />
      </LazyDisclosure>
      <LazyDisclosure label={t("versions")}>
        <Versions setId={setId} />
      </LazyDisclosure>
    </div>
  );
}

function Languages({ setId }: { setId: string }) {
  const t = useTranslations("evaluations.health");
  const names = useTranslations("evaluations.question.languages");
  const coverage = useQuery({
    queryKey: queryKeys.evaluations.languageCoverage(setId),
    queryFn: () => getLanguageCoverage(setId),
  });
  const data = coverage.data;
  return (
    <SectionState
      isLoading={coverage.isLoading}
      error={coverage.error}
      onRetry={() => void coverage.refetch()}
    >
      <PlainTable
        label={t("languages")}
        rows={data?.items ?? []}
        rowId={(row) => row.language}
        emptyTitle={t("noLanguages")}
        columns={[
          {
            id: "language",
            header: t("language"),
            cell: ({ language }) => {
              const known = LANGUAGES.find((code) => code === language);
              return known ? names(known) : language;
            },
          },
          {
            id: "questions",
            header: t("questions"),
            align: "end",
            cell: (row) => row.question_count,
          },
          {
            id: "answers",
            header: t("withAnswer"),
            align: "end",
            cell: (row) => row.has_expected_answer_count,
          },
          {
            id: "enough",
            header: t("enough"),
            cell: (row) =>
              row.has_insufficient_coverage ? t("tooFew") : t("yes"),
          },
        ]}
      />
      {data?.unlabelled_count ? (
        <p className="text-app-ink-muted mt-3 text-sm">
          {t("unlabelled", { count: data.unlabelled_count })}
        </p>
      ) : null}
    </SectionState>
  );
}

function Versions({ setId }: { setId: string }) {
  const t = useTranslations("evaluations.health");
  const versions = useQuery({
    queryKey: queryKeys.evaluations.setVersions(setId),
    queryFn: () => listDatasetVersions(setId),
  });
  return (
    <PlainTable
      label={t("versions")}
      rows={versions.data?.items ?? []}
      rowId={(row) => row.version_id}
      isLoading={versions.isLoading}
      error={versions.error}
      onRetry={() => void versions.refetch()}
      emptyTitle={t("noVersions")}
      columns={[
        {
          id: "version",
          header: t("version"),
          cell: (row) => row.version_number,
        },
        {
          id: "questions",
          header: t("questions"),
          align: "end",
          cell: (row) => row.question_count,
        },
        {
          id: "published",
          header: t("published"),
          cell: (row) => <When value={row.published_at ?? row.created_at} />,
        },
      ]}
    />
  );
}
