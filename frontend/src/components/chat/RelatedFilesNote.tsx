import Link from "next/link";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import type { RelatedSourcesRecord } from "@/lib/api/trust_metadata";

const MAX_FILES = 3;

function documentHref(documentId: string): string {
  return `/documents/${encodeURIComponent(documentId)}`;
}

/**
 * What the relations between files changed in one answer: a source with a newer
 * version, and files that joined the context because another source needs them.
 * Renders nothing for most answers. The API names only files the reader may open.
 */
export function RelatedFilesNote({
  related,
}: {
  related: RelatedSourcesRecord | null | undefined;
}) {
  const t = useTranslations("chat.trustPanel.related");
  const outdated = related?.outdated ?? [];
  // A successor is named by its own line already.
  const used = (related?.sources ?? []).filter((source) => !source.successor);
  if (outdated.length === 0 && used.length === 0) {
    return null;
  }
  const reason = (code: string): string =>
    t.has(`reasons.${code}`) ? t(`reasons.${code}`) : t("reasons.related");

  return (
    <div
      className="text-app-ink-muted mt-3 space-y-1 text-sm"
      data-testid="related-files-note"
    >
      {outdated.slice(0, MAX_FILES).map((source) => (
        <p key={source.document_id} className="break-words">
          {t.rich(source.removed ? "outdatedReplaced" : "outdatedNotice", {
            current: (chunks: ReactNode) => (
              <Link
                href={documentHref(source.current_document_id)}
                className="app-focus text-app-accent hover:underline"
              >
                <bdi>{chunks}</bdi>
              </Link>
            ),
            currentName: source.current_filename,
            old: source.filename,
          })}
        </p>
      ))}
      {used.length > 0 ? (
        <div className="flex flex-wrap gap-x-3 gap-y-1">
          <span>{t("usedTitle")}:</span>
          {used.slice(0, MAX_FILES).map((source) => (
            <span key={source.document_id}>
              <Link
                href={documentHref(source.document_id)}
                className="app-focus text-app-accent hover:underline"
              >
                <bdi>{source.filename}</bdi>
              </Link>{" "}
              ({reason(source.reason)})
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}
