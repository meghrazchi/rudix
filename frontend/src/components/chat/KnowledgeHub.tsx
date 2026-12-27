import Link from "next/link";
import { useTranslations } from "next-intl";

import { AgentRunTimeline } from "@/components/chat/AgentRunTimeline";
import { RetrievalDebug } from "@/components/chat/RetrievalDebug";
import { agreementLevelLabel } from "@/components/chat/ConflictIndicators";
import { buildChatPipelineHref } from "@/components/chat/chat-session-utils";
import { formatScore, getFileTypeLabel } from "@/components/chat/chat-format";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { AgentRunTimelineController } from "@/components/chat/hooks/useAgentRunTimeline";
import type { CitationPanelController } from "@/components/chat/hooks/useCitationPanel";
import type { ChatCitationResponse } from "@/lib/api/chat";

function SourceList({
  title,
  citations,
  onOpen,
}: {
  title: string;
  citations: ChatCitationResponse[];
  onOpen: (citation: ChatCitationResponse) => void;
}) {
  const tc = useTranslations("chat.page");
  return (
    <div>
      <h3 className="text-app-ink-muted text-sm font-medium">{title}</h3>
      <ul className="-mx-2 mt-1">
        {citations.map((citation, index) => (
          <li key={`${citation.document_id}:${citation.chunk_id}:${index}`}>
            <button
              type="button"
              onClick={() => onOpen(citation)}
              className="app-focus hover:bg-app-subtle w-full rounded-lg px-2 py-2 text-start"
            >
              <span
                dir="auto"
                className="text-app-ink block truncate text-start text-sm"
                title={citation.filename ?? tc("unknownDocument")}
              >
                {citation.filename ?? tc("unknownDocument")}
              </span>
              <span className="text-app-ink-muted flex flex-wrap gap-x-2 text-xs">
                <span>{getFileTypeLabel(citation.filename)}</span>
                {citation.page_number ? (
                  <span>
                    {tc("citationPositionPage", { page: citation.page_number })}
                  </span>
                ) : citation.source_section ? (
                  <span dir="auto" className="max-w-full truncate">
                    {citation.source_section}
                  </span>
                ) : null}
                <span>
                  {tc("citationScoreLower", {
                    score: formatScore(citation.score),
                  })}
                </span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Every source of the selected answer, with run and retrieval details. */
export function KnowledgeHub({
  panel,
  agentRun,
  selectedCitationTurn,
  canDecideApprovals,
  showDebugDetails,
}: {
  panel: CitationPanelController;
  agentRun: AgentRunTimelineController;
  selectedCitationTurn: ChatTurn | null;
  canDecideApprovals: boolean;
  showDebugDetails: boolean;
}) {
  const tc = useTranslations("chat.page");
  const tt = useTranslations("chat.trustPanel");
  const { setPreviewCitationSet, setIsKnowledgeHubOpen } = panel;
  const response = selectedCitationTurn?.response ?? null;
  const pipelineHref = response ? buildChatPipelineHref(response) : null;

  const openCitation = (citation: ChatCitationResponse) => {
    const { citations } = response!;
    setPreviewCitationSet({
      citations,
      initialIndex: citations.indexOf(citation),
    });
    setIsKnowledgeHubOpen(false);
  };
  const inDocuments = (ids: string[]) =>
    response!.citations.filter((citation) =>
      ids.includes(citation.document_id),
    );

  return (
    <>
      {!response ? (
        <p className="text-app-ink-muted text-sm">{tc("sourceDocsAsk")}</p>
      ) : response.conflict_detected ? (
        <div className="space-y-4">
          <div>
            <p className="text-app-danger text-sm font-medium">
              {agreementLevelLabel(response.agreement_level, tt)}
            </p>
            <p className="text-app-ink text-sm">{tt("conflict.comparison")}</p>
            {response.conflict_summary ? (
              <p className="text-app-ink-muted mt-1 text-sm">
                {response.conflict_summary}
              </p>
            ) : null}
          </div>
          <SourceList
            title={tt("conflict.preferredSources")}
            citations={inDocuments(response.preferred_document_ids)}
            onOpen={openCitation}
          />
          <SourceList
            title={tt("conflict.conflictingSources")}
            citations={inDocuments(response.conflicting_document_ids)}
            onOpen={openCitation}
          />
        </div>
      ) : response.not_found ? (
        <p className="text-app-ink-muted text-sm">{tc("sourceDocsNotFound")}</p>
      ) : response.citations.length === 0 ? (
        <p className="text-app-ink-muted text-sm">{tc("sourceDocsNone")}</p>
      ) : (
        <>
          <SourceList
            title={tc("sourceDocsTitle")}
            citations={response.citations}
            onOpen={openCitation}
          />
          {pipelineHref ? (
            <Link
              href={pipelineHref}
              className="app-focus text-app-accent mt-3 inline-block rounded text-sm hover:underline"
            >
              {tc("viewPipelineRun")}
            </Link>
          ) : null}
        </>
      )}

      <AgentRunTimeline
        agentRun={agentRun}
        canDecideApprovals={canDecideApprovals}
      />
      <RetrievalDebug
        selectedCitationTurn={selectedCitationTurn}
        showDebugDetails={showDebugDetails}
      />
    </>
  );
}
