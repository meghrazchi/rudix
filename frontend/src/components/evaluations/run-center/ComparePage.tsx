"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";

import {
  getComparison,
  getReferenceRun,
  getRun,
  listRuns,
  setReferenceRun,
} from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";
import { score, shortId } from "@/lib/evaluations/run-format";

import { ChangedQuestions } from "./ChangedQuestions";
import {
  ActionError,
  buttonClass,
  Cell,
  DataTable,
  inputClass,
  linkClass,
  Page,
  Panel,
  QueryGate,
  Row,
  useCanManage,
} from "./ui";

export function ComparePage({
  runId,
  initialReference,
}: {
  runId: string;
  initialReference?: string;
}) {
  const t = useTranslations("evaluations.runCenter.comparison");
  const client = useQueryClient();
  const canManage = useCanManage();
  const [chosen, setChosen] = useState(initialReference ?? "");

  const run = useQuery({
    queryKey: queryKeys.evaluations.run(runId),
    queryFn: () => getRun(runId),
  });
  const setId = run.data?.evaluation_set_id ?? "";
  const candidates = useQuery({
    queryKey: queryKeys.evaluations.runs({
      evaluation_set_id: setId,
      status: "completed",
    }),
    queryFn: () =>
      listRuns({
        evaluation_set_id: setId,
        status: "completed",
        limit: 50,
      }),
    enabled: setId !== "",
  });
  const pinned = useQuery({
    queryKey: ["evaluations", "reference-run", setId],
    queryFn: () => getReferenceRun(setId),
    enabled: setId !== "",
  });
  const reference = chosen || pinned.data?.reference_run_id || "";
  const comparison = useQuery({
    queryKey: queryKeys.evaluations.compare(runId, reference),
    queryFn: () => getComparison(runId, reference),
    enabled: reference !== "",
  });
  const pin = useMutation({
    mutationFn: (value: string | null) => setReferenceRun(setId, value),
    onSuccess: () =>
      client.invalidateQueries({
        queryKey: ["evaluations", "reference-run", setId],
      }),
  });
  const report = comparison.data;
  const metrics = Object.entries(report?.metrics ?? {});

  return (
    <Page
      title={t("title", { id: shortId(runId) })}
      actions={
        <Link className={linkClass} href={`/evaluations/runs/${runId}`}>
          {t("back")}
        </Link>
      }
    >
      <QueryGate query={run}>
        <Panel>
          <div className="flex flex-wrap items-end gap-2">
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-medium">{t("reference")}</span>
              <select
                className={`${inputClass} sm:w-72`}
                value={reference}
                onChange={(event) => setChosen(event.target.value)}
              >
                <option value="">{t("choose")}</option>
                {candidates.data?.items
                  .filter((item) => item.evaluation_run_id !== runId)
                  .map((item) => (
                    <option
                      key={item.evaluation_run_id}
                      value={item.evaluation_run_id}
                    >
                      {item.run_name || shortId(item.evaluation_run_id)}
                      {item.evaluation_run_id === pinned.data?.reference_run_id
                        ? ` (${t("pinned")})`
                        : ""}
                    </option>
                  ))}
              </select>
            </label>
            {canManage && reference ? (
              <button
                type="button"
                className={buttonClass}
                disabled={pin.isPending}
                onClick={() =>
                  pin.mutate(
                    reference === pinned.data?.reference_run_id
                      ? null
                      : reference,
                  )
                }
              >
                {reference === pinned.data?.reference_run_id
                  ? t("unpin")
                  : t("pin")}
              </button>
            ) : null}
          </div>
          <ActionError error={pin.error} />
        </Panel>
        {reference === "" ? (
          <p className="text-sm">{t("noReference")}</p>
        ) : (
          <QueryGate query={comparison}>
            {report ? (
              <>
                {!report.comparable ? (
                  <p role="alert" className="text-sm font-semibold">
                    {t("notComparable")}
                  </p>
                ) : null}
                {report.fingerprint_differences.length ? (
                  <Panel title={t("differences")}>
                    <DataTable
                      caption={t("differences")}
                      headers={[t("field"), t("reference"), t("candidate")]}
                    >
                      {report.fingerprint_differences.map((entry) => (
                        <Row key={entry.field}>
                          <Cell>
                            <code>{entry.field}</code>
                          </Cell>
                          <Cell>{String(entry.reference ?? "-")}</Cell>
                          <Cell>{String(entry.candidate ?? "-")}</Cell>
                        </Row>
                      ))}
                    </DataTable>
                  </Panel>
                ) : null}
                <Panel title={t("metrics")}>
                  <DataTable
                    caption={t("metrics")}
                    headers={[
                      t("metric"),
                      t("reference"),
                      t("candidate"),
                      t("difference"),
                      t("interval"),
                      t("p"),
                      t("result"),
                    ]}
                  >
                    {metrics.map(([name, block]) => (
                      <Row key={name}>
                        <Cell>
                          <code>{name}</code>
                        </Cell>
                        <Cell>{score(block.reference)}</Cell>
                        <Cell>{score(block.candidate)}</Cell>
                        <Cell>{score(block.difference)}</Cell>
                        <Cell>
                          {block.ci
                            ? `${score(block.ci.low)} - ${score(block.ci.high)}`
                            : "-"}
                        </Cell>
                        <Cell>{score(block.p_value)}</Cell>
                        <Cell>
                          {block.regression
                            ? t("regression")
                            : block.improvement
                              ? t("improvement")
                              : block.not_comparable_reason
                                ? t("judgeDiffers")
                                : block.insufficient_data
                                  ? t("insufficient")
                                  : t("noChange")}
                        </Cell>
                      </Row>
                    ))}
                  </DataTable>
                </Panel>
                <ChangedQuestions
                  key={reference}
                  runId={runId}
                  referenceRunId={reference}
                />
              </>
            ) : null}
          </QueryGate>
        )}
      </QueryGate>
    </Page>
  );
}
