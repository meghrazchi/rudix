"use client";

import { FileText, RotateCw, X } from "lucide-react";
import { useTranslations } from "next-intl";

import { Badge, type BadgeTone } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { IconButton } from "@/components/ui/IconButton";
import type {
  UploadProgressItem,
  UploadProgressItemState,
  UploadProgressState,
} from "@/components/documents/upload/types";

const TONE: Record<UploadProgressItemState, BadgeTone> = {
  pending: "neutral",
  uploading: "accent",
  queued: "success",
  queued_duplicate: "warning",
  success: "success",
  failed: "danger",
  canceled: "neutral",
};

export function isActive({ state }: UploadProgressItem): boolean {
  return state === "pending" || state === "uploading";
}

type UploadQueueProps = {
  progress: UploadProgressState;
  canUpload: boolean;
  onCancelAll: () => void;
  onCancelItem: (index: number) => void;
  onRetryItem: (index: number) => void;
};

/** Every file of the running upload, with what can be done about it. */
export function UploadQueue({
  progress,
  canUpload,
  onCancelAll,
  onCancelItem,
  onRetryItem,
}: UploadQueueProps) {
  const t = useTranslations("documents.uploadModal");
  const tStates = useTranslations("states");
  const active = progress.items.filter(isActive).length;
  const done = t("queueProgress", {
    done: progress.completed,
    total: progress.total,
  });
  return (
    <section className="space-y-3">
      <div className="flex min-h-8 items-center gap-3">
        <h3 className="me-auto font-medium">{t("queueTitle", { active })}</h3>
        <span className="text-app-ink-muted">{done}</span>
        {active > 0 && canUpload ? (
          <Button size="sm" onClick={onCancelAll}>
            {t("cancelAll")}
          </Button>
        ) : null}
      </div>
      <progress
        aria-label={done}
        className="accent-app-accent h-1.5 w-full"
        value={progress.completed}
        max={progress.total}
      />
      <ul className="divide-app-border max-h-56 divide-y overflow-y-auto">
        {progress.items.map((item, index) => (
          <li
            key={`${item.fileName}-${index}`}
            className="flex min-h-12 items-center gap-3 py-2"
          >
            <FileText
              aria-hidden="true"
              className="text-app-ink-subtle h-4 w-4 shrink-0"
            />
            <div className="min-w-0 flex-1">
              <p dir="auto" className="truncate font-medium">
                {item.fileName}
              </p>
              {item.message ? (
                <p className="text-app-ink-muted mt-0.5 break-words">
                  {item.message}
                  {item.requestId
                    ? ` (${tStates("traceId")} ${item.requestId})`
                    : null}
                </p>
              ) : null}
            </div>
            <Badge tone={TONE[item.state]}>{t(`state.${item.state}`)}</Badge>
            {item.state === "failed" && item.canRetry && canUpload ? (
              <IconButton
                size="sm"
                label={t("retryFile", { name: item.fileName })}
                icon={<RotateCw aria-hidden="true" className="h-4 w-4" />}
                onClick={() => onRetryItem(index)}
              />
            ) : null}
            {isActive(item) && canUpload ? (
              <IconButton
                size="sm"
                label={t("cancelFile", { name: item.fileName })}
                icon={<X aria-hidden="true" className="h-4 w-4" />}
                onClick={() => onCancelItem(index)}
              />
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}
