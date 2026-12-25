"use client";

import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { StatusText } from "@/components/documents/StatusText";
import { statusTone } from "@/components/documents/list/documents-list-format";
import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import {
  previewCollectionRules,
  type DynamicRuleSet,
} from "@/lib/api/collections";
import type { DocumentStatus } from "@/lib/api/documents";
import { getApiErrorMessage } from "@/lib/api/errors";

const PREVIEW_LIMIT = 20;

type RulePreviewProps = { collectionId: string; ruleSet: DynamicRuleSet };

/** The documents the rules match now, asked for on demand. */
export function RulePreview({ collectionId, ruleSet }: RulePreviewProps) {
  const t = useTranslations("collections.rules");
  const tStatus = useTranslations("documents.detail.statuses");
  const preview = useMutation({
    mutationFn: () =>
      previewCollectionRules(collectionId, ruleSet, PREVIEW_LIMIT),
  });

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-3">
        <span className="text-app-ink font-medium">{t("previewTitle")}</span>
        <Button
          size="sm"
          onClick={() => preview.mutate()}
          disabled={preview.isPending}
        >
          {preview.isPending ? t("running") : t("runPreview")}
        </Button>
      </div>

      {preview.isPending ? (
        <LoadingState compact title={t("matching")} />
      ) : null}
      {preview.isError ? (
        <p role="alert" className="text-app-danger">
          {getApiErrorMessage(preview.error)}
        </p>
      ) : null}
      {preview.isSuccess ? (
        <>
          <p className="text-app-ink-muted">
            <span>{t("matches", { n: preview.data.total })}</span>
            {preview.data.total > PREVIEW_LIMIT ? (
              <span className="ms-1">{t("first20")}</span>
            ) : null}
          </p>
          {preview.data.items.length > 0 ? (
            <ul className="divide-app-border max-h-44 divide-y overflow-y-auto">
              {preview.data.items.map((doc) => (
                <li
                  key={doc.document_id}
                  className="flex items-center gap-3 py-2"
                >
                  <span className="text-app-ink min-w-0 flex-1 truncate">
                    {doc.filename}
                  </span>
                  <StatusText
                    label={tStatus(doc.status as DocumentStatus)}
                    tone={statusTone(doc.status)}
                  />
                </li>
              ))}
            </ul>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
