import { useMemo, useState } from "react";

import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  citationDisplayTitle,
  getCitationSourceHref,
  isExternalHref,
} from "@/components/chat/chat-citations";
import { triggerBlobDownload } from "@/components/chat/chat-format";
import type { ChatCitationResponse } from "@/lib/api/chat";
import { downloadDocumentFile } from "@/lib/api/documents";

export function useCitationPanel({
  activeSessionId,
}: {
  /** The chat the reader comes back to from an opened file. */
  activeSessionId: string | null;
}) {
  const tc = useTranslations("chat.page");
  const [previewCitationSet, setPreviewCitationSet] = useState<{
    citations: ChatCitationResponse[];
    initialIndex: number;
  } | null>(null);
  const [isKnowledgeHubOpen, setIsKnowledgeHubOpen] = useState(false);
  const [copiedCitationKey, setCopiedCitationKey] = useState<string | null>(
    null,
  );

  const citationDownloadMutation = useMutation({
    mutationFn: (citation: ChatCitationResponse) =>
      downloadDocumentFile(citation.document_id),
    onSuccess: (blob, citation) => {
      triggerBlobDownload(
        blob,
        citation.filename?.trim() || `document-${citation.document_id}`,
      );
    },
  });

  const previewCitationIndex = useMemo(() => {
    if (!previewCitationSet || previewCitationSet.citations.length === 0) {
      return -1;
    }
    return Math.min(
      Math.max(previewCitationSet.initialIndex, 0),
      previewCitationSet.citations.length - 1,
    );
  }, [previewCitationSet]);
  const activePreviewCitation =
    previewCitationSet && previewCitationIndex >= 0
      ? previewCitationSet.citations[previewCitationIndex]
      : null;
  const activePreviewCitationTitle = activePreviewCitation
    ? citationDisplayTitle(activePreviewCitation, tc("unknownDocument"))
    : null;
  const activePreviewCitationSourceHref = activePreviewCitation
    ? getCitationSourceHref(activePreviewCitation, activeSessionId)
    : null;
  const isActivePreviewCitationSourceExternal =
    activePreviewCitationSourceHref !== null &&
    isExternalHref(activePreviewCitationSourceHref);
  const activePreviewCitationKey = activePreviewCitation
    ? `${activePreviewCitation.document_id}:${activePreviewCitation.chunk_id ?? ""}:${previewCitationIndex}`
    : null;
  // The set holds every citation of the answer, so an index is the number shown in it.
  const relatedPreviewCitations = useMemo(() => {
    if (!previewCitationSet || previewCitationIndex < 0) {
      return [];
    }
    return previewCitationSet.citations
      .map((citation, index) => ({ citation, index }))
      .filter(
        ({ citation, index }) =>
          index !== previewCitationIndex &&
          citation.document_id ===
            previewCitationSet.citations[previewCitationIndex].document_id,
      );
  }, [previewCitationIndex, previewCitationSet]);

  /** Shows another source of the same answer. */
  const showPreviewCitation = (index: number) =>
    setPreviewCitationSet(
      previewCitationSet && { ...previewCitationSet, initialIndex: index },
    );

  return {
    previewCitationSet,
    setPreviewCitationSet,
    showPreviewCitation,
    isKnowledgeHubOpen,
    setIsKnowledgeHubOpen,
    copiedCitationKey,
    setCopiedCitationKey,
    citationDownloadMutation,
    previewCitationIndex,
    activePreviewCitation,
    activePreviewCitationTitle,
    activePreviewCitationSourceHref,
    isActivePreviewCitationSourceExternal,
    activePreviewCitationKey,
    relatedPreviewCitations,
  };
}

export type CitationPanelController = ReturnType<typeof useCitationPanel>;
