import { CircleCheck, CircleHelp, TriangleAlert } from "lucide-react";
import { useTranslations } from "next-intl";

import {
  citationDisplayTitle,
  citedFileCount,
} from "@/components/chat/chat-citations";
import type { TrustPanelCitation } from "@/components/chat/trust-panel/trust-types";
import type { ChatCitationResponse } from "@/lib/api/chat";
import type {
  AnswerTrustMetadataResponse,
  ClaimSupportRecord,
} from "@/lib/api/trust_metadata";

type SupportStatus = ClaimSupportRecord["support_status"];

const CLAIM_LOOK = {
  yes: { icon: CircleCheck, tone: "text-app-success" },
  partly: { icon: TriangleAlert, tone: "text-app-warning" },
  no: { icon: CircleHelp, tone: "text-app-danger" },
} as const;

function claimResult(status: SupportStatus): keyof typeof CLAIM_LOOK {
  if (status === "supported") return "yes";
  if (status === "partially_supported" || status === "conflicting") {
    return "partly";
  }
  return "no";
}

/**
 * Why an answer can or cannot be relied on, in the words of a reader: how well
 * the files support it, the reasons, and each checked statement with the
 * sources behind it. Scores and pipeline details are in the expert view.
 */
export function TrustOverview({
  category,
  notices,
  trustMetadata,
  citations,
  onOpenCitation,
}: {
  category: "low" | "medium" | "high";
  /** Whole sentences written for readers, such as the note of a policy. */
  notices: string[];
  trustMetadata: AnswerTrustMetadataResponse | null | undefined;
  citations: TrustPanelCitation[];
  onOpenCitation: (citation: TrustPanelCitation) => void;
}) {
  const t = useTranslations("chat.trustPanel.overview");
  const tp = useTranslations("chat.trustPanel");
  const tc = useTranslations("chat.page");
  const reasons = (trustMetadata?.confidence?.reasons ?? [])
    .filter((reason) => t.has(`reasons.${reason.code}`))
    .map((reason) => t(`reasons.${reason.code}`));
  const lines = [...reasons, ...notices];
  const claims = trustMetadata?.grounded_verification?.claims ?? [];
  const sourcesOf = (claim: ClaimSupportRecord) =>
    [...new Set(claim.citation_indices)].filter((number) =>
      Boolean(citations[number - 1]),
    );

  return (
    <div className="space-y-6">
      <section>
        <h3 className="text-app-ink text-base font-semibold">
          {t(`support.${category}`)}
        </h3>
        {citations.length > 0 ? (
          <p className="text-app-ink-muted mt-1 text-sm">
            {t("basis", {
              files: citedFileCount(citations as ChatCitationResponse[]),
            })}
          </p>
        ) : null}
        {lines.length > 0 ? (
          <ul className="text-app-ink mt-2 list-disc space-y-1 ps-5 text-sm">
            {lines.map((line) => (
              <li key={line} dir="auto" className="text-start">
                {line}
              </li>
            ))}
          </ul>
        ) : null}
      </section>

      {claims.length > 0 ? (
        <section>
          <h3 className="text-app-ink-muted text-sm font-medium">
            {t("claimsTitle")}
          </h3>
          <ul className="mt-2 space-y-3">
            {claims.map((claim) => {
              const result = claimResult(claim.support_status);
              const { icon: Icon, tone } = CLAIM_LOOK[result];
              return (
                <li key={claim.claim_index} className="flex gap-2 text-sm">
                  <Icon
                    aria-hidden="true"
                    className={`mt-0.5 h-4 w-4 shrink-0 ${tone}`}
                  />
                  <div className="min-w-0">
                    <p dir="auto" className="text-app-ink text-start">
                      {claim.claim_text}
                    </p>
                    <p className="text-app-ink-muted mt-0.5 flex flex-wrap gap-x-3">
                      <span>{t(`claim.${result}`)}</span>
                      {sourcesOf(claim).map((number) => (
                        <button
                          key={number}
                          type="button"
                          onClick={() => onOpenCitation(citations[number - 1])}
                          className="app-focus text-app-accent rounded hover:underline"
                        >
                          {tc("sourceNumber", { number })}
                        </button>
                      ))}
                    </p>
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}

      {citations.length > 0 ? (
        <section>
          <h3 className="text-app-ink-muted text-sm font-medium">
            {tc("sourcesMetric")}
          </h3>
          <ol className="-mx-2 mt-1">
            {citations.map((citation, index) => (
              <li key={`${citation.document_id}:${index}`}>
                <button
                  type="button"
                  onClick={() => onOpenCitation(citation)}
                  className="app-focus hover:bg-app-subtle flex w-full gap-3 rounded-lg px-2 py-1.5 text-start text-sm"
                >
                  <span className="text-app-ink-muted tabular-nums">
                    {index + 1}
                  </span>
                  <span className="text-app-ink min-w-0 break-words">
                    <bdi>
                      {citationDisplayTitle(
                        citation as ChatCitationResponse,
                        tp("unknownDocument"),
                      )}
                    </bdi>
                    {citation.page_number ? (
                      <span className="text-app-ink-muted ms-2 text-xs">
                        {tc("citationPositionPage", {
                          page: citation.page_number,
                        })}
                      </span>
                    ) : null}
                  </span>
                </button>
              </li>
            ))}
          </ol>
        </section>
      ) : null}
    </div>
  );
}
