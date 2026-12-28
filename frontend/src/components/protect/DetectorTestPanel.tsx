"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { useChangeError } from "@/components/protect/parts";
import { Field } from "@/components/ui/Field";
import { Textarea } from "@/components/ui/Input";
import { testContentDetector } from "@/lib/api/content-protection";
import type {
  ContentDetector,
  DetectorTest,
} from "@/lib/schemas/content-protection";

function Result({ result }: { result: DetectorTest }) {
  const t = useTranslations("protect");
  if (result.error) return <p>{t("detectors.testUnfinished")}</p>;
  if (!result.matched) return <p>{t("detectors.noMatch")}</p>;
  return (
    <>
      <p className="font-semibold">
        {t("findings.matches", { count: result.count })}
        {result.confidence ? `, ${t(`confidence.${result.confidence}`)}` : null}
      </p>
      <ul>
        {Object.entries(result.categories).map(([name, count]) => (
          <li key={name}>
            {t.has(`category.${name}`) ? t(`category.${name}`) : name}: {count}
          </li>
        ))}
      </ul>
    </>
  );
}

/** Try a saved detector on a text. The text is not kept anywhere. */
export function DetectorTestPanel({
  detector,
  onClose,
}: {
  detector: ContentDetector;
  onClose: () => void;
}) {
  const t = useTranslations("protect");
  const changeError = useChangeError();
  const [text, setText] = useState("");
  const test = useMutation({
    mutationFn: (value: string) => testContentDetector(detector.id, value),
    gcTime: 0,
  });
  return (
    <FormDrawer
      title={t("detectors.testNamed", { name: detector.name })}
      submitLabel={t("detectors.test")}
      canSubmit={text.trim() !== ""}
      pending={test.isPending}
      error={changeError(test.error)}
      onSubmit={() => test.mutate(text)}
      onClose={onClose}
    >
      <Field
        label={t("detectors.testText")}
        hint={t(
          detector.kind === "topic"
            ? "detectors.testTopicHint"
            : "detectors.testHint",
        )}
      >
        <Textarea
          rows={6}
          maxLength={20_000}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
      </Field>
      <div aria-live="polite" className="text-sm">
        {test.data ? <Result result={test.data} /> : null}
      </div>
    </FormDrawer>
  );
}
