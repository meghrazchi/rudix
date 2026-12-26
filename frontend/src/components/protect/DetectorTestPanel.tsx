"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  Field,
  INPUT,
  MutationError,
  Overlay,
  PRIMARY_BUTTON,
} from "@/components/protect/ui";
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
  const [text, setText] = useState("");
  const test = useMutation({
    mutationFn: (value: string) => testContentDetector(detector.id, value),
    gcTime: 0,
  });
  return (
    <Overlay
      title={t("detectors.testNamed", { name: detector.name })}
      onClose={onClose}
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          test.mutate(text);
        }}
      >
        <Field
          label={t("detectors.testText")}
          hint={t(
            detector.kind === "topic"
              ? "detectors.testTopicHint"
              : "detectors.testHint",
          )}
        >
          {(control) => (
            <textarea
              {...control}
              rows={6}
              maxLength={20_000}
              value={text}
              onChange={(event) => setText(event.target.value)}
              className={INPUT}
            />
          )}
        </Field>
        <button
          type="submit"
          className={PRIMARY_BUTTON}
          disabled={test.isPending || !text.trim()}
        >
          {t("detectors.test")}
        </button>
        <div aria-live="polite" className="text-sm">
          {test.data ? <Result result={test.data} /> : null}
        </div>
        <MutationError error={test.error} />
      </form>
    </Overlay>
  );
}
