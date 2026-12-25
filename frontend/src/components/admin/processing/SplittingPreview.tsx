"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { Facts } from "@/components/admin/kit/Section";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select, Textarea } from "@/components/ui/Input";
import { previewChunkingProfile } from "@/lib/api/chunking-profiles";
import { getApiErrorMessage } from "@/lib/api/errors";
import type { ChunkingProfileConfigInput } from "@/lib/schemas/chunking-profiles";

const FILE_TYPES = ["txt", "md", "pdf", "docx"] as const;
const MAX_SAMPLE = 20_000;

/** Tries the values of the form on a text before anything is saved. */
export function SplittingPreview({
  config,
}: {
  /** Null while the form holds a wrong value. */
  config: ChunkingProfileConfigInput | null;
}) {
  const t = useTranslations("adminProcessing.splitting.preview");
  const [text, setText] = useState(() => t("sample"));
  const [fileType, setFileType] = useState<(typeof FILE_TYPES)[number]>("txt");
  const mutation = useMutation({ mutationFn: previewChunkingProfile });
  const result = mutation.data;
  const isTooLong = text.length > MAX_SAMPLE;
  return (
    <div className="space-y-4">
      <Field
        label={t("text")}
        hint={t("hint")}
        error={isTooLong ? t("tooLong", { max: MAX_SAMPLE }) : null}
      >
        <Textarea
          rows={6}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
      </Field>
      <Field label={t("fileType")}>
        <Select
          value={fileType}
          onChange={(event) =>
            setFileType(event.target.value as (typeof FILE_TYPES)[number])
          }
        >
          {FILE_TYPES.map((type) => (
            <option key={type} value={type}>
              {type.toUpperCase()}
            </option>
          ))}
        </Select>
      </Field>
      <Button
        disabled={!config || !text.trim() || isTooLong}
        loading={mutation.isPending}
        onClick={
          config
            ? () =>
                mutation.mutate({
                  config,
                  sample_text: text,
                  file_type: fileType,
                })
            : undefined
        }
      >
        {t("run")}
      </Button>
      {mutation.isError ? (
        <Notice tone="danger">{getApiErrorMessage(mutation.error)}</Notice>
      ) : null}
      {result ? (
        <div role="status" className="space-y-4">
          <Facts
            items={[
              { label: t("parts"), value: result.chunk_count },
              { label: t("average"), value: result.avg_tokens },
              { label: t("largest"), value: result.max_tokens },
              { label: t("method"), value: result.strategy_used },
              {
                label: t("reasons"),
                value: result.reason_codes.join(", ") || t("asConfigured"),
              },
            ]}
          />
          {result.warnings.map((warning) => (
            <Notice key={warning} tone="warning">
              {warning}
            </Notice>
          ))}
          <ol className="border-app-border border-t text-sm">
            {result.sample_chunks.map((chunk) => (
              <li
                key={`${chunk.chunk_index}:${chunk.chunk_level}`}
                className="border-app-border border-b py-2"
              >
                <span className="text-app-ink block break-words">
                  {chunk.section_path ?? t("noHeading")}
                </span>
                <span className="text-app-ink-subtle">
                  {t(chunk.is_parent ? "parentPart" : "part", {
                    number: chunk.chunk_index + 1,
                    tokens: chunk.token_count,
                    level: chunk.chunk_level,
                  })}
                </span>
              </li>
            ))}
          </ol>
        </div>
      ) : null}
    </div>
  );
}
