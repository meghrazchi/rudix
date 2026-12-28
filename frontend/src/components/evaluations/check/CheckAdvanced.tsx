"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { Controller, useWatch, type UseFormReturn } from "react-hook-form";

import type { CheckForm } from "@/components/evaluations/check/check-schema";
import { DocumentPicker } from "@/components/evaluations/shared/DocumentPicker";
import { LazyDisclosure } from "@/components/evaluations/shared/LazyDisclosure";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { listChunkingProfiles } from "@/lib/api/chunking-profiles";
import { listDatasetVersions } from "@/lib/api/evaluations";
import { listModelProfiles } from "@/lib/api/model-profiles";
import { queryKeys } from "@/lib/api/query";

const EXECUTORS = ["chat_pipeline", "legacy_rag", "agent_task"] as const;
const SPLITS = ["all", "test", "dev"] as const;

/** Settings most checks never need. Each says what happens when left alone. */
export function CheckAdvanced({
  form,
  engineV2,
}: {
  form: UseFormReturn<CheckForm>;
  engineV2: boolean;
}) {
  const t = useTranslations("evaluations.check");
  const { control, register, formState } = form;
  const [setId, faithfulness, relevance, correctness] = useWatch({
    control,
    name: ["setId", "faithfulness", "relevance", "correctness"],
  });
  const models = useQuery({
    queryKey: ["evaluations", "models"],
    queryFn: listModelProfiles,
  });
  const chunking = useQuery({
    queryKey: ["evaluations", "chunking-profiles"],
    queryFn: () => listChunkingProfiles(),
  });
  const versions = useQuery({
    queryKey: queryKeys.evaluations.setVersions(setId),
    queryFn: () => listDatasetVersions(setId),
    enabled: engineV2 && setId !== "",
  });
  const modelNames = [
    ...new Set((models.data?.items ?? []).map((item) => item.base_model)),
  ];
  const message = (name: keyof CheckForm) => {
    const key = formState.errors[name]?.message;
    return key ? t(`invalid.${key}`) : undefined;
  };
  const number = (name: "topK" | "trials" | "maxCost") => (
    <Field label={t(name)} hint={t(`${name}Hint`)} error={message(name)}>
      <Input inputMode="decimal" dir="ltr" {...register(name)} />
    </Field>
  );
  const model = (name: "modelName" | "judgeModel") => (
    <Field label={t(name)} hint={t(`${name}Hint`)}>
      <Select {...register(name)}>
        <option value="">{t("asInWorkspace")}</option>
        {modelNames.map((item) => (
          <option key={item} value={item}>
            {item}
          </option>
        ))}
      </Select>
    </Field>
  );

  return (
    <LazyDisclosure label={t("advanced")}>
      <div className="space-y-5">
        <Field label={t("name")} hint={t("nameHint")} error={message("name")}>
          <Input {...register("name")} />
        </Field>
        {model("modelName")}
        {number("topK")}
        <Checkbox
          label={t("rerank")}
          description={t("rerankHint")}
          {...register("rerank")}
        />
        <Controller
          control={control}
          name="documents"
          render={({ field }) => (
            <DocumentPicker
              label={t("documents")}
              hint={t("documentsHint")}
              max={50}
              value={field.value}
              onChange={field.onChange}
            />
          )}
        />
        {chunking.data?.profiles.length ? (
          <fieldset className="space-y-2">
            <legend className="text-app-ink font-medium">
              {t("chunking")}
            </legend>
            <p className="text-app-ink-subtle">{t("chunkingHint")}</p>
            {chunking.data.profiles.map((profile) => (
              <Checkbox
                key={profile.profile_id}
                label={profile.name}
                value={profile.profile_id}
                {...register("chunkingProfileIds")}
              />
            ))}
            {message("chunkingProfileIds") ? (
              <p role="alert" className="text-app-danger">
                {message("chunkingProfileIds")}
              </p>
            ) : null}
          </fieldset>
        ) : null}
        <fieldset className="space-y-2">
          <legend className="text-app-ink font-medium">{t("judge")}</legend>
          <p className="text-app-ink-subtle">{t("judgeHint")}</p>
          <Checkbox label={t("faithfulness")} {...register("faithfulness")} />
          <Checkbox label={t("relevance")} {...register("relevance")} />
          {engineV2 ? (
            <Checkbox label={t("correctness")} {...register("correctness")} />
          ) : null}
        </fieldset>
        {faithfulness || relevance || correctness ? model("judgeModel") : null}
        {engineV2 ? (
          <>
            {number("maxCost")}
            {number("trials")}
            <Field label={t("version")} hint={t("versionHint")}>
              <Select {...register("datasetVersion")}>
                <option value="">{t("latest")}</option>
                {versions.data?.items.map((item) => (
                  <option key={item.version_id} value={item.version_number}>
                    {t("versionNumber", { version: item.version_number })}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={t("split")} hint={t("splitHint")}>
              <Select {...register("split")}>
                <option value="">{t("byServer")}</option>
                {SPLITS.map((value) => (
                  <option key={value} value={value}>
                    {t(`splits.${value}`)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={t("executor")} hint={t("executorHint")}>
              <Select {...register("executor")}>
                <option value="">{t("byServer")}</option>
                {EXECUTORS.map((value) => (
                  <option key={value} value={value}>
                    {t(`executors.${value}`)}
                  </option>
                ))}
              </Select>
            </Field>
          </>
        ) : null}
      </div>
    </LazyDisclosure>
  );
}
