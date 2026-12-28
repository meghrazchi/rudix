"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm, useWatch } from "react-hook-form";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { useChangeError, useFieldError } from "@/components/protect/parts";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { saveContentDetector } from "@/lib/api/content-protection";
import { protectKeys } from "@/lib/api/protect-keys";
import type {
  ContentDetector,
  DetectorKind,
} from "@/lib/schemas/content-protection";
import { detectorBody, detectorFormSchema } from "@/lib/schemas/protect-forms";

// The form holds the fields of every kind; the schema checks those of the chosen one.
type Form = {
  kind: DetectorKind;
  name: string;
  enabled: boolean;
  blocks_answers: boolean;
  pattern: string;
  ignore_case: boolean;
  positive_examples: string;
  negative_examples: string;
  terms: string;
  min_count: string;
  within_words: string;
  description: string;
  examples: string;
};
type TextField = {
  [K in keyof Form]: Form[K] extends string ? K : never;
}[keyof Form];

const CREATABLE: DetectorKind[] = ["regex", "keywords", "topic"];
const FIELDS: Record<DetectorKind, { name: TextField; rows?: number }[]> = {
  builtin_pii: [],
  regex: [
    { name: "pattern" },
    { name: "positive_examples", rows: 3 },
    { name: "negative_examples", rows: 3 },
  ],
  keywords: [
    { name: "terms", rows: 5 },
    { name: "min_count" },
    { name: "within_words" },
  ],
  topic: [
    { name: "description", rows: 3 },
    { name: "examples", rows: 6 },
  ],
};

function initialValues(detector: ContentDetector | null): Form {
  const config = detector?.config ?? {};
  const text = (key: string, fallback = "") => {
    const value = config[key] ?? fallback;
    return Array.isArray(value) ? value.join("\n") : String(value);
  };
  return {
    kind: detector?.kind ?? "regex",
    name: detector?.name ?? "",
    enabled: detector?.enabled ?? true,
    blocks_answers: detector?.blocks_answers ?? false,
    pattern: text("pattern"),
    ignore_case: config.ignore_case === true,
    positive_examples: text("positive_examples"),
    negative_examples: text("negative_examples"),
    terms: text("terms"),
    min_count: text("min_count", "1"),
    within_words: text("within_words"),
    description: text("description"),
    examples: text("examples"),
  };
}

export function DetectorDialog({
  detector,
  onClose,
}: {
  detector: ContentDetector | null;
  onClose: () => void;
}) {
  const t = useTranslations("protect");
  const common = useTranslations("common");
  const changeError = useChangeError();
  const fieldError = useFieldError();
  const queryClient = useQueryClient();
  const form = useForm<Form>({
    // The union validates the fields of one kind and drops the others.
    resolver: zodResolver(detectorFormSchema) as never,
    defaultValues: initialValues(detector),
  });
  const kind = useWatch({ control: form.control, name: "kind" });
  const { errors } = form.formState;
  const save = useMutation({
    mutationFn: (values: Form) =>
      saveContentDetector(
        detector,
        detectorBody(detectorFormSchema.parse(values)),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: protectKeys.detectors,
      });
      onClose();
    },
  });

  return (
    <FormDrawer
      title={detector ? t("detectors.edit") : t("detectors.create")}
      submitLabel={common("save")}
      canSubmit
      pending={save.isPending}
      error={changeError(save.error)}
      onSubmit={() => void form.handleSubmit((values) => save.mutate(values))()}
      onClose={onClose}
    >
      {detector ? null : (
        <Field label={t("detectors.kind")} hint={t(`kindHelp.${kind}`)}>
          <Select {...form.register("kind")}>
            {CREATABLE.map((key) => (
              <option key={key} value={key}>
                {t(`kind.${key}`)}
              </option>
            ))}
          </Select>
        </Field>
      )}
      <Field label={t("common.name")} error={fieldError(errors.name?.message)}>
        <Input {...form.register("name")} />
      </Field>
      {FIELDS[kind].map(({ name, rows }) => (
        <Field
          key={name}
          label={t(`detectorField.${name}`)}
          hint={t(`detectorFieldHint.${name}`)}
          error={fieldError(errors[name]?.message)}
        >
          {rows ? (
            <Textarea {...form.register(name)} rows={rows} />
          ) : (
            <Input {...form.register(name)} />
          )}
        </Field>
      ))}
      {kind === "regex" ? (
        <Checkbox
          label={t("detectorField.ignore_case")}
          {...form.register("ignore_case")}
        />
      ) : null}
      {kind === "topic" ? (
        <Checkbox
          label={t("detectors.blocksAnswers")}
          description={t("detectors.blocksAnswersHint")}
          {...form.register("blocks_answers")}
        />
      ) : null}
      <Checkbox label={t("detectors.enabled")} {...form.register("enabled")} />
    </FormDrawer>
  );
}
