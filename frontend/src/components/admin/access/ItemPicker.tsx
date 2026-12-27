"use client";

import { useMemo } from "react";
import { useTranslations } from "next-intl";

import {
  SearchPicker,
  type PickerOption,
} from "@/components/admin/kit/SearchPicker";
import { useJobWords } from "@/components/admin/processing/jobWords";
import { loadRecentQuestions } from "@/components/pipeline/use-recent-questions";
import { listCollections } from "@/lib/api/collections";
import { listSyncRuns } from "@/lib/api/connector-sync";
import { listConnectorConnections } from "@/lib/api/connectors";
import { listDocuments } from "@/lib/api/documents";
import { listEvaluationRuns } from "@/lib/api/evaluations";
import { listFailedJobs } from "@/lib/api/failed-jobs";
import { listVerifiedAnswers } from "@/lib/api/verified-answers";

const SHOWN = 10;
/** Lists without a search: the latest entries, filtered in the picker. */
const LATEST = 50;
const SOURCES = 10;
const RUNS_PER_SOURCE = 5;

const savedAnswers = async (query: string): Promise<PickerOption[]> =>
  (
    await listVerifiedAnswers({ query: query || undefined, limit: SHOWN })
  ).items.map((item) => ({ id: item.answer_id, name: item.question }));

/** What can be picked by name. `jobType` puts the kind of a job in words. */
const LOADERS = {
  document: async (query: string) =>
    (await listDocuments({ search: query, limit: SHOWN })).items.map(
      (item) => ({ id: item.document_id, name: item.filename }),
    ),
  collection: async (query: string) =>
    (await listCollections({ search: query, limit: SHOWN })).items.map(
      (item) => ({ id: item.collection_id, name: item.name }),
    ),
  saved_answer: savedAnswers,
  knowledge_card: savedAnswers,
  connector: async () =>
    (await listConnectorConnections()).items.map((item) => ({
      id: item.id,
      name: item.display_name,
      detail: item.provider.display_name,
    })),
  connector_sync: async () => {
    const { items } = await listConnectorConnections();
    const runs = await Promise.all(
      items.slice(0, SOURCES).map(async (source) =>
        (await listSyncRuns(source.id, RUNS_PER_SOURCE)).items.map((run) => ({
          id: run.id,
          name: source.display_name,
          at: run.started_at,
        })),
      ),
    );
    return runs.flat().sort((a, b) => (b.at ?? "").localeCompare(a.at ?? ""));
  },
  chat_message: async () =>
    (await loadRecentQuestions()).map((item) => ({
      id: item.id,
      name: item.question,
      at: item.askedAt,
    })),
  evaluation_run: async () =>
    (await listEvaluationRuns({ limit: LATEST })).items.map((item) => ({
      id: item.evaluation_run_id,
      name: item.run_name || item.evaluation_run_id.slice(0, 8),
      at: item.created_at,
    })),
  failed_job: async (_query: string, jobType: (type: string) => string) =>
    (await listFailedJobs({ page_size: LATEST })).items.map((item) => ({
      id: item.id,
      name: jobType(item.job_type),
      detail: item.error_code ?? undefined,
      at: item.last_attempted_at,
    })),
} satisfies Record<
  string,
  (query: string, jobType: (type: string) => string) => Promise<PickerOption[]>
>;

export type ItemKind = keyof typeof LOADERS;
const SEARCHED: readonly ItemKind[] = [
  "document",
  "collection",
  "saved_answer",
  "knowledge_card",
];

export const canPick = (kind: string): kind is ItemKind => kind in LOADERS;

/** Finds one item of a kind by its name, or by a pasted ID. */
export function ItemPicker({
  kind,
  label,
  hint,
  error,
  required,
  value,
  onSelect,
}: {
  kind: ItemKind;
  label: string;
  hint?: string;
  error?: string | null;
  required?: boolean;
  value: PickerOption | null;
  onSelect: (item: PickerOption | null) => void;
}) {
  const t = useTranslations("adminKit.picker");
  const word = useJobWords();
  const source = useMemo(
    () => ({
      key: kind,
      filterHere: !SEARCHED.includes(kind),
      load: (query: string): Promise<PickerOption[]> =>
        LOADERS[kind](query, (type) => word("jobTypes", type)),
    }),
    [kind, word],
  );
  return (
    <SearchPicker
      acceptId
      label={label}
      placeholder={t("placeholder")}
      hint={hint}
      error={error}
      required={required}
      source={source}
      value={value}
      onSelect={onSelect}
    />
  );
}
