"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useRef, useState } from "react";
import { useForm, useWatch } from "react-hook-form";

import { listChunkingProfiles } from "@/lib/api/chunking-profiles";
import { dryRun, startRun } from "@/lib/api/evaluation-runs";
import { listDatasetVersions, listEvaluationSets } from "@/lib/api/evaluations";
import { queryKeys } from "@/lib/api/query";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

import { RunEstimate } from "./RunEstimate";
import {
  runFormDefaults,
  runFormSchema,
  toRunOptions,
  type RunForm,
} from "./start-run-schema";
import {
  ActionError,
  buttonClass,
  Field,
  inputClass,
  primaryClass,
  QueryGate,
} from "./ui";

export function StartRunDialog({
  onClose,
  onStarted,
}: {
  onClose: () => void;
  onStarted: (runId: string) => void;
}) {
  const t = useTranslations("evaluations.runCenter.start");
  const containerRef = useRef<HTMLDivElement | null>(null);
  useOverlayFocus({ isOpen: true, containerRef, onClose });
  // One key per dialog and settings: a repeated click starts one run.
  const [attempt] = useState(() => crypto.randomUUID());

  const form = useForm<RunForm>({
    resolver: zodResolver(runFormSchema),
    defaultValues: runFormDefaults,
  });
  const setId = useWatch({ control: form.control, name: "evaluationSetId" });
  const errors = form.formState.errors;
  const message = (key: string | undefined) =>
    key ? t(`validation.${key}`) : undefined;

  const sets = useQuery({
    queryKey: queryKeys.evaluations.sets,
    queryFn: () => listEvaluationSets({ limit: 100, offset: 0 }),
  });
  const versions = useQuery({
    queryKey: queryKeys.evaluations.setVersions(setId),
    queryFn: () => listDatasetVersions(setId),
    enabled: setId !== "",
  });
  const profiles = useQuery({
    queryKey: ["evaluations", "chunking-profiles"],
    queryFn: () => listChunkingProfiles(),
  });
  const estimate = useMutation({
    mutationFn: (values: RunForm) =>
      dryRun(values.evaluationSetId, toRunOptions(values)),
  });
  const start = useMutation({
    mutationFn: (values: RunForm) => {
      const options = toRunOptions(values);
      const key = `ui-${attempt}-${hash(JSON.stringify([values.evaluationSetId, options]))}`;
      return startRun(values.evaluationSetId, options, key);
    },
    onSuccess: (result) => onStarted(result.evaluation_run_id),
  });

  const text = (name: "runName" | "judgeModel", label: string) => (
    <Field label={label} error={message(errors[name]?.message)}>
      <input className={inputClass} {...form.register(name)} />
    </Field>
  );
  const number = (
    name: "trials" | "topK" | "maxCost",
    label: string,
    step: string,
  ) => (
    <Field label={label} error={message(errors[name]?.message)}>
      <input
        type="number"
        step={step}
        className={inputClass}
        {...form.register(name)}
      />
    </Field>
  );
  const check = (
    name:
      | "rerank"
      | "allowDraft"
      | "faithfulness"
      | "relevance"
      | "correctness",
  ) => (
    <label className="flex items-center gap-2 text-sm">
      <input type="checkbox" {...form.register(name)} />
      {t(name)}
    </label>
  );

  return (
    <div
      className="bg-app-overlay fixed inset-0 z-50 flex items-start justify-center overflow-y-auto p-4"
      role="presentation"
    >
      <div
        ref={containerRef}
        role="dialog"
        aria-modal="true"
        aria-label={t("title")}
        className="bg-app-surface w-full max-w-2xl rounded-xl p-5"
      >
        <h2 className="mb-3 text-lg font-semibold">{t("title")}</h2>
        <QueryGate query={sets}>
          <form
            noValidate
            className="grid gap-3 sm:grid-cols-2"
            onSubmit={form.handleSubmit((values) => start.mutate(values))}
            // An estimate is for the settings it was made with.
            onChange={() => estimate.reset()}
          >
            <Field
              label={t("dataset")}
              error={message(errors.evaluationSetId?.message)}
            >
              <select
                className={inputClass}
                {...form.register("evaluationSetId", {
                  // A version number of another dataset must not be sent.
                  onChange: () => form.setValue("datasetVersion", ""),
                })}
              >
                <option value="">{t("choose")}</option>
                {sets.data?.items.map((item) => (
                  <option
                    key={item.evaluation_set_id}
                    value={item.evaluation_set_id}
                  >
                    {item.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={t("version")}>
              <select
                className={inputClass}
                {...form.register("datasetVersion")}
              >
                <option value="">{t("latest")}</option>
                {versions.data?.items.map((item) => (
                  <option key={item.version_id} value={item.version_number}>
                    {item.version_number}
                  </option>
                ))}
              </select>
            </Field>
            <Field label={t("executor")}>
              <select className={inputClass} {...form.register("executor")}>
                <option value="">{t("serverDefault")}</option>
                <option value="legacy_rag">{t("executorLegacy")}</option>
                <option value="chat_pipeline">{t("executorChat")}</option>
                <option value="agent_task">{t("executorAgent")}</option>
              </select>
            </Field>
            <Field label={t("split")}>
              <select className={inputClass} {...form.register("split")}>
                <option value="">{t("serverDefault")}</option>
                <option value="test">test</option>
                <option value="dev">dev</option>
                <option value="all">{t("splitAll")}</option>
              </select>
            </Field>
            {text("runName", t("runName"))}
            {number("trials", t("trials"), "1")}
            {number("topK", t("topK"), "1")}
            {number("maxCost", t("maxCost"), "0.01")}
            {text("judgeModel", t("judgeModel"))}
            <Field
              label={t("targets")}
              error={message(errors.chunkingProfileIds?.message)}
            >
              <select
                multiple
                className={inputClass}
                {...form.register("chunkingProfileIds")}
              >
                {profiles.data?.profiles.map((item) => (
                  <option key={item.profile_id} value={item.profile_id}>
                    {item.name}
                  </option>
                ))}
              </select>
            </Field>
            <fieldset className="flex flex-col gap-1">
              <legend className="text-sm font-medium">{t("judge")}</legend>
              {check("faithfulness")}
              {check("relevance")}
              {check("correctness")}
            </fieldset>
            <div className="flex flex-col gap-1">
              {check("rerank")}
              {check("allowDraft")}
            </div>
            <div className="flex flex-col gap-2 sm:col-span-2">
              {estimate.data ? <RunEstimate result={estimate.data} /> : null}
              <ActionError error={start.error ?? estimate.error} />
              <div className="flex flex-wrap justify-end gap-2">
                <button type="button" className={buttonClass} onClick={onClose}>
                  {t("close")}
                </button>
                <button
                  type="button"
                  className={buttonClass}
                  disabled={estimate.isPending}
                  onClick={form.handleSubmit((values) =>
                    estimate.mutate(values),
                  )}
                >
                  {t("estimate")}
                </button>
                <button
                  type="submit"
                  className={primaryClass}
                  disabled={start.isPending}
                >
                  {t("start")}
                </button>
              </div>
            </div>
          </form>
        </QueryGate>
      </div>
    </div>
  );
}

function hash(value: string): string {
  let result = 0;
  for (let index = 0; index < value.length; index += 1) {
    result = (result * 31 + value.charCodeAt(index)) >>> 0;
  }
  return result.toString(36);
}
