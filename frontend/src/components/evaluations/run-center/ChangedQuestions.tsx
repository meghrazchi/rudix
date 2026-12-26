"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { listChangedItems } from "@/lib/api/evaluation-runs";
import { queryKeys } from "@/lib/api/query";

import {
  buttonClass,
  Cell,
  DataTable,
  inputClass,
  Panel,
  QueryGate,
  Row,
} from "./ui";

/** The questions that changed between pass and fail, with both answers. */
export function ChangedQuestions({
  runId,
  referenceRunId,
  targetIndex,
}: {
  runId: string;
  referenceRunId: string;
  targetIndex: number;
}) {
  const t = useTranslations("evaluations.runCenter.comparison");
  const root = useTranslations("evaluations.runCenter");
  const [change, setChange] = useState<"" | "regressed" | "fixed">("");
  const [after, setAfter] = useState<string[]>([]);
  const params = {
    reference_run_id: referenceRunId,
    target_index: targetIndex,
    change: change || undefined,
    after_question_id: after.at(-1),
    limit: 20,
  };
  const query = useQuery({
    queryKey: queryKeys.evaluations.compare(runId, referenceRunId, params),
    queryFn: () => listChangedItems(runId, params),
  });
  const items = query.data?.items ?? [];
  const answer = (value: string | null | undefined, restricted?: boolean) =>
    restricted ? (
      <em>{t("restricted")}</em>
    ) : (
      <span dir="auto">{value || t("noAnswer")}</span>
    );

  return (
    <Panel title={t("changed")}>
      <select
        aria-label={t("changeFilter")}
        className={`${inputClass} mb-2 sm:w-56`}
        value={change}
        onChange={(event) => {
          setChange(event.target.value as typeof change);
          setAfter([]);
        }}
      >
        <option value="">{t("anyChange")}</option>
        <option value="regressed">{root("change.regressed")}</option>
        <option value="fixed">{root("change.fixed")}</option>
      </select>
      <QueryGate
        query={query}
        empty={items.length === 0}
        emptyTitle={t("noChanged")}
      >
        <DataTable
          caption={t("changed")}
          headers={[
            t("question"),
            t("change"),
            t("referenceAnswer"),
            t("candidateAnswer"),
          ]}
        >
          {items.map((item) => (
            <Row key={item.question_id}>
              <Cell>
                <bdi>{item.question}</bdi>
              </Cell>
              <Cell>{root(`change.${item.change}`)}</Cell>
              <Cell>
                {answer(
                  item.reference_answer,
                  item.reference_answer_restricted,
                )}
              </Cell>
              <Cell>
                {answer(
                  item.candidate_answer,
                  item.candidate_answer_restricted,
                )}
              </Cell>
            </Row>
          ))}
        </DataTable>
        <div className="mt-2 flex gap-2">
          <button
            type="button"
            className={buttonClass}
            disabled={after.length === 0}
            onClick={() => setAfter(after.slice(0, -1))}
          >
            {root("previous")}
          </button>
          <button
            type="button"
            className={buttonClass}
            disabled={!query.data?.next_after_question_id}
            onClick={() =>
              setAfter([...after, String(query.data?.next_after_question_id)])
            }
          >
            {root("next")}
          </button>
        </div>
      </QueryGate>
    </Panel>
  );
}
