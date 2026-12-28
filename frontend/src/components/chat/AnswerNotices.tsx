import type { ReactNode } from "react";

import { TriangleAlert } from "lucide-react";
import { useTranslations } from "next-intl";

import { ConflictWarningCard } from "@/components/chat/ConflictIndicators";
import { NewerVersionNote } from "@/components/chat/RelatedFilesNote";
import { citationDisplayTitle } from "@/components/chat/chat-citations";
import type { ChatTurn } from "@/components/chat/chat-types";

/** Names shown before "and others" would be needed; more would hide the message. */
const MAX_NAMES = 3;

function Notice({ children }: { children: ReactNode }) {
  return (
    <div className="text-app-ink mb-4 flex items-start gap-2 text-sm">
      <TriangleAlert
        aria-hidden="true"
        className="text-app-warning mt-0.5 h-4 w-4 shrink-0"
      />
      <div className="min-w-0 space-y-1">{children}</div>
    </div>
  );
}

/** What to know before relying on an answer, with what to do about it. */
export function AnswerNotices({
  response,
  onOpenCitation,
}: {
  response: ChatTurn["response"];
  onOpenCitation: (citationIndex: number) => void;
}) {
  const tc = useTranslations("chat.page");
  if (response.not_found) return null;

  const outdated = response.trust_metadata?.related_sources?.outdated ?? [];
  // A file with a named newer version is not listed a second time.
  const replaced = new Set(outdated.map((source) => source.document_id));
  const oldNames = new Set(
    response.citations
      .filter(
        (citation) =>
          (citation.doc_stale_warning ||
            citation.doc_expired_warning ||
            citation.doc_is_excluded_status) &&
          !replaced.has(citation.document_id),
      )
      .map((citation) =>
        citationDisplayTitle(citation, tc("documentFallback")),
      ),
  );
  // Older messages have no score: that says nothing about the answer.
  const isWeak =
    response.confidence_category === "low" && response.confidence_score > 0;

  return (
    <>
      <ConflictWarningCard response={response} onOpen={onOpenCitation} />
      {isWeak ? (
        <Notice>
          <p>{tc("lowConfidenceWarning")}</p>
        </Notice>
      ) : response.citation_validation_failed ? (
        <Notice>
          <p>{tc("citationValidationFailed")}</p>
        </Notice>
      ) : null}
      {outdated.length > 0 ? (
        <Notice>
          <NewerVersionNote outdated={outdated} />
        </Notice>
      ) : null}
      {oldNames.size > 0 ? (
        <Notice>
          <p>
            {tc("staleCitationsNotice")}{" "}
            {[...oldNames].slice(0, MAX_NAMES).map((name, index) => (
              <span key={name}>
                {index > 0 ? " · " : null}
                <bdi>{name}</bdi>
              </span>
            ))}
          </p>
        </Notice>
      ) : null}
    </>
  );
}
