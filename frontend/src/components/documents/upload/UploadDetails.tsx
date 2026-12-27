"use client";

import { useMemo } from "react";
import { useLocale, useTranslations } from "next-intl";

import type { CollectionSearchList } from "@/components/collections/useCollectionSearchList";
import { UploadCollectionSelect } from "@/components/documents/list/UploadCollectionSelect";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import type { CollectionListItemResponse } from "@/lib/api/collections";
import {
  UPLOAD_LANGUAGES,
  UPLOAD_RETENTION_CLASSES,
  type UploadDocumentMetadata,
} from "@/lib/api/documents";

export const NO_DETAILS = {
  collection: "",
  tags: "",
  source: "",
  language: "",
  retention: "",
  notes: "",
};
export type UploadDetailValues = typeof NO_DETAILS;

export function toMetadata(values: UploadDetailValues): UploadDocumentMetadata {
  return {
    collection_id: values.collection || null,
    source: values.source.trim() || null,
    language: values.language || null,
    retention_class: values.retention || null,
    notes: values.notes.trim() || null,
    tags: values.tags
      .split(",")
      .map((tag) => tag.trim())
      .filter(Boolean),
  };
}

type UploadDetailsProps = {
  values: UploadDetailValues;
  onChange: (changed: Partial<UploadDetailValues>) => void;
  collections: CollectionListItemResponse[];
  collectionSearch?: CollectionSearchList;
  disabled: boolean;
};

/** Facts for all files of the next upload; everything has a default. */
export function UploadDetails({
  values,
  onChange,
  collections,
  collectionSearch,
  disabled,
}: UploadDetailsProps) {
  const t = useTranslations("documents.uploadModal");
  const locale = useLocale();
  const languageNames = useMemo(
    () => new Intl.DisplayNames([locale], { type: "language" }),
    [locale],
  );
  return (
    <details className="border-app-border rounded-lg border">
      <summary className="app-focus cursor-pointer rounded-lg px-4 py-3 font-medium">
        {t("detailsToggle")}
      </summary>
      <div className="grid gap-4 px-4 pb-4 sm:grid-cols-2">
        <UploadCollectionSelect
          collections={collections}
          collectionSearch={collectionSearch}
          value={values.collection}
          onChange={(collection) => onChange({ collection })}
          disabled={disabled}
        />
        <div className="sm:col-span-2">
          <Field label={t("tagsLabel")} hint={t("tagsHint")}>
            <Input
              value={values.tags}
              onChange={(event) => onChange({ tags: event.target.value })}
              disabled={disabled}
            />
          </Field>
        </div>
        <div className="sm:col-span-2">
          <Field label={t("sourceLabel")} hint={t("sourceHint")}>
            <Input
              value={values.source}
              onChange={(event) => onChange({ source: event.target.value })}
              maxLength={512}
              disabled={disabled}
            />
          </Field>
        </div>
        <Field label={t("languageLabel")}>
          <Select
            value={values.language}
            onChange={(event) => onChange({ language: event.target.value })}
            disabled={disabled}
          >
            <option value="">{t("languageAuto")}</option>
            {UPLOAD_LANGUAGES.map(({ code, label }) => (
              <option key={code} value={code}>
                {languageNames.of(code) ?? label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("retentionLabel")}>
          <Select
            value={values.retention}
            onChange={(event) => onChange({ retention: event.target.value })}
            disabled={disabled}
          >
            <option value="">{t("retentionDefault")}</option>
            {UPLOAD_RETENTION_CLASSES.map(({ value }) => (
              <option key={value} value={value}>
                {t(`retentionClass.${value}`)}
              </option>
            ))}
          </Select>
        </Field>
        <div className="sm:col-span-2">
          <Field label={t("notesLabel")}>
            <Textarea
              value={values.notes}
              onChange={(event) => onChange({ notes: event.target.value })}
              maxLength={4096}
              rows={2}
              disabled={disabled}
            />
          </Field>
        </div>
      </div>
    </details>
  );
}
