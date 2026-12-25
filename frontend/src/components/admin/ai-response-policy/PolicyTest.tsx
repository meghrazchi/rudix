"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  CONFIDENCE,
  SOURCES,
} from "@/components/admin/ai-response-policy/policyDraft";
import { useRuleText } from "@/components/admin/ai-response-policy/use-rule-text";
import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { NumberField, readNumber } from "@/components/admin/kit/NumberField";
import { Facts } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import {
  previewAiResponsePolicy,
  type AiResponsePolicyResponse,
} from "@/lib/api/ai-response-policy";
import { getApiErrorMessage } from "@/lib/api/errors";

/** What the rules would do with a made-up question. Changes nothing. */
export function PolicyTest({
  policy,
  onClose,
}: {
  policy: AiResponsePolicyResponse;
  onClose: () => void;
}) {
  const t = useTranslations("adminAnswerRules");
  const ruleText = useRuleText();
  const [values, setValues] = useState({
    question: "",
    confidence: "0.8",
    citations: "1",
    stale: "0",
  });
  const set = (change: Partial<typeof values>) =>
    setValues((current) => ({ ...current, ...change }));
  const confidence = readNumber(values.confidence, CONFIDENCE);
  const citations = readNumber(values.citations, SOURCES);
  const stale = readNumber(values.stale, SOURCES);
  const mutation = useMutation({
    mutationFn: previewAiResponsePolicy,
  });
  const result = mutation.data;
  const reasons = [
    ...(result?.violated_rules ?? []),
    ...(result?.warning_flags ?? []),
  ];
  return (
    <FormDrawer
      title={t("test.title", { name: policy.policy_name })}
      submitLabel={t("test.run")}
      canSubmit={
        values.question.trim() !== "" &&
        confidence != null &&
        citations != null &&
        stale != null
      }
      pending={mutation.isPending}
      error={mutation.isError ? getApiErrorMessage(mutation.error) : null}
      onSubmit={() =>
        mutation.mutate({
          question: values.question.trim(),
          confidence_score: confidence!,
          citation_count: citations!,
          stale_source_count: stale!,
          policy_id: policy.policy_id,
        })
      }
      onClose={onClose}
    >
      <p className="text-app-ink-muted">{t("test.explain")}</p>
      <Field label={t("test.question")} required>
        <Input
          value={values.question}
          maxLength={1024}
          onChange={(event) => set({ question: event.target.value })}
        />
      </Field>
      <NumberField
        label={t("test.confidence")}
        required
        value={values.confidence}
        onChange={(value) => set({ confidence: value })}
        {...CONFIDENCE}
      />
      <NumberField
        label={t("test.citations")}
        required
        value={values.citations}
        onChange={(value) => set({ citations: value })}
        {...SOURCES}
      />
      <NumberField
        label={t("test.stale")}
        required
        value={values.stale}
        onChange={(value) => set({ stale: value })}
        {...SOURCES}
      />
      {result ? (
        <div role="status" className="border-app-border border-t pt-5">
          <Facts
            columns={1}
            items={[
              {
                label: t("test.result"),
                value: (
                  <StateText
                    label={t(`outcomes.${result.outcome}`)}
                    tone={result.outcome === "allowed" ? "neutral" : "warning"}
                  />
                ),
              },
              ...(reasons.length > 0
                ? [
                    {
                      label: t("decisions.why"),
                      value: reasons.map(ruleText).join(" "),
                    },
                  ]
                : []),
              ...(result.refusal_message
                ? [
                    {
                      label: t("fields.refusal"),
                      value: result.refusal_message,
                    },
                  ]
                : []),
              ...(result.disclaimer_text
                ? [
                    {
                      label: t("fields.disclaimer"),
                      value: result.disclaimer_text,
                    },
                  ]
                : []),
            ]}
          />
        </div>
      ) : null}
    </FormDrawer>
  );
}
