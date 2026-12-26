"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useState } from "react";

import {
  deleteCalibrationExample,
  getCalibration,
  listCalibrationExamples,
  startCalibration,
} from "@/lib/api/evaluation-runs";
import { record, score } from "@/lib/evaluations/run-format";

import { CalibrationExampleForm } from "./CalibrationExampleForm";
import {
  ActionError,
  buttonClass,
  Cell,
  ConfirmDelete,
  DataTable,
  Page,
  Panel,
  primaryClass,
  QueryGate,
  Row,
  useCanManage,
} from "./ui";

export function CalibrationPage() {
  const t = useTranslations("evaluations.runCenter.calibration");
  const root = useTranslations("evaluations.runCenter");
  const client = useQueryClient();
  const canManage = useCanManage();
  const [after, setAfter] = useState<string[]>([]);
  const status = useQuery({
    queryKey: ["evaluations", "calibration", "status"],
    queryFn: getCalibration,
  });
  const examples = useQuery({
    queryKey: ["evaluations", "calibration", "examples", after.at(-1) ?? ""],
    queryFn: () => listCalibrationExamples(after.at(-1)),
  });
  const refresh = () =>
    client.invalidateQueries({ queryKey: ["evaluations", "calibration"] });
  const calibrate = useMutation({
    mutationFn: startCalibration,
    onSuccess: refresh,
  });
  const [doomed, setDoomed] = useState<string | null>(null);
  const remove = useMutation({
    mutationFn: deleteCalibrationExample,
    onSuccess: refresh,
    onSettled: () => setDoomed(null),
  });
  const state = status.data;
  const items = examples.data?.items ?? [];

  return (
    <Page
      title={t("title")}
      actions={
        canManage ? (
          <button
            type="button"
            className={primaryClass}
            disabled={calibrate.isPending}
            onClick={() => calibrate.mutate()}
          >
            {t("run")}
          </button>
        ) : null
      }
    >
      <ActionError error={calibrate.error ?? remove.error} />
      {calibrate.isSuccess ? (
        <p role="status" className="text-sm">
          {t("started")}
        </p>
      ) : null}
      <QueryGate query={status}>
        {state ? (
          <Panel title={t("judge")}>
            <p className="text-sm">
              {state.judge.provider} / {state.judge.model} (
              {state.judge.prompt_version})
            </p>
            <p className="text-sm font-semibold">
              {state.verified ? t("verified") : t("unverified")}
              {state.stale ? ` - ${t("stale")}` : ""}
            </p>
            <p className="text-sm">
              {t("counts", {
                examples: state.example_count,
                errors: state.judge_errors ?? 0,
              })}
            </p>
            <DataTable
              caption={t("agreement")}
              headers={[t("metric"), t("labels"), t("agreement")]}
            >
              {Object.entries(state.metrics ?? {}).map(([name, value]) => (
                <Row key={name}>
                  <Cell>
                    <code>{name}</code>
                  </Cell>
                  <Cell>{String(record(value).n ?? 0)}</Cell>
                  <Cell>{score(record(value).agreement_rate)}</Cell>
                </Row>
              ))}
            </DataTable>
          </Panel>
        ) : null}
      </QueryGate>
      {canManage ? <CalibrationExampleForm onSaved={refresh} /> : null}
      <Panel title={t("examples")}>
        <QueryGate
          query={examples}
          empty={items.length === 0}
          emptyTitle={t("empty")}
        >
          <DataTable
            caption={t("examples")}
            headers={[t("question"), t("answer"), t("scores"), t("actions")]}
          >
            {items.map((item) => (
              <Row key={item.example_id}>
                <Cell>
                  <bdi>{item.question}</bdi>
                </Cell>
                <Cell>
                  <bdi>{item.answer}</bdi>
                </Cell>
                <Cell>
                  {Object.entries(item.human_scores)
                    .map(([name, value]) => `${name}: ${value}`)
                    .join(", ")}
                </Cell>
                <Cell>
                  {canManage ? (
                    <button
                      type="button"
                      className={buttonClass}
                      disabled={remove.isPending}
                      onClick={() => setDoomed(item.example_id)}
                    >
                      {t("delete")}
                    </button>
                  ) : null}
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
              disabled={!examples.data?.next_after_id}
              onClick={() =>
                setAfter([...after, String(examples.data?.next_after_id)])
              }
            >
              {root("next")}
            </button>
          </div>
        </QueryGate>
      </Panel>
      {doomed ? (
        <ConfirmDelete
          question={t("confirmDelete")}
          pending={remove.isPending}
          onCancel={() => setDoomed(null)}
          onConfirm={() => remove.mutate(doomed)}
        />
      ) : null}
    </Page>
  );
}
