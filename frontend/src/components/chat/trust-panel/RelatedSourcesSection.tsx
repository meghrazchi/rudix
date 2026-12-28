import Link from "next/link";
import { useTranslations } from "next-intl";

import {
  SectionHeader,
  StatRow,
  WarningBanner,
} from "@/components/chat/trust-panel/TrustPrimitives";
import type { RelatedSourcesRecord } from "@/lib/api/trust_metadata";

/**
 * Related sources (R14-09): documents related to the top sources that joined the
 * answer context, each with the relation reason. Hidden when relations changed nothing.
 */
export function RelatedSourcesSection({
  relatedSources,
}: {
  relatedSources: RelatedSourcesRecord | null;
}) {
  const t = useTranslations("chat.trustPanel.related");
  if (relatedSources == null) {
    return null;
  }
  const reason = (code: string): string => {
    const key = `reasons.${code}`;
    return t.has(key) ? t(key) : t("reasons.related");
  };

  return (
    <div className="space-y-2" data-testid="trust-related-sources">
      <SectionHeader icon="hub" label={t("title")} />
      {relatedSources.unavailable ? (
        <WarningBanner tone="neutral">{t("unavailable")}</WarningBanner>
      ) : relatedSources.sources.length === 0 ? (
        <p className="text-app-ink-muted text-xs">{t("none")}</p>
      ) : (
        <ul className="space-y-1">
          {relatedSources.sources.map((source) => (
            <li
              key={source.document_id}
              className="flex flex-wrap items-center justify-between gap-2 text-xs"
            >
              <Link
                href={`/documents/${encodeURIComponent(source.document_id)}`}
                className="text-app-accent font-medium hover:underline"
              >
                {source.filename}
              </Link>
              <span className="text-app-ink-muted">
                {reason(source.reason)}
              </span>
            </li>
          ))}
        </ul>
      )}
      <div className="grid grid-cols-2 gap-x-6 gap-y-0.5">
        {relatedSources.added_chunk_count ? (
          <StatRow
            label={t("addedPassages")}
            value={String(relatedSources.added_chunk_count)}
          />
        ) : null}
        {relatedSources.superseded_document_ids.length ? (
          <StatRow
            label={t("superseded")}
            value={String(relatedSources.superseded_document_ids.length)}
          />
        ) : null}
        {relatedSources.copies_removed_count ? (
          <StatRow
            label={t("copiesRemoved")}
            value={String(relatedSources.copies_removed_count)}
          />
        ) : null}
        {relatedSources.injection_dropped_count ? (
          <StatRow
            label={t("injectionDropped")}
            value={String(relatedSources.injection_dropped_count)}
          />
        ) : null}
      </div>
    </div>
  );
}
