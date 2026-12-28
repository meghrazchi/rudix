import { queryOptions } from "@tanstack/react-query";

import { getDocumentPassage } from "@/lib/api/documents";
import { queryKeys } from "@/lib/api/query";

/** A passage that was just loaded opens again without a request. */
const FRESH_MS = 60_000;

export type PassageRef = {
  documentId: string;
  chunkId: string;
  /** The citation's offsets in its chunk; null when the exact place is not known. */
  start?: number | null;
  end?: number | null;
};

/** One definition for the opened passage and for loading it ahead. */
export function passageQuery({ documentId, chunkId, start, end }: PassageRef) {
  return queryOptions({
    queryKey: queryKeys.documents.passage(documentId, chunkId, start, end),
    queryFn: ({ signal }) =>
      getDocumentPassage(documentId, chunkId, { start, end, signal }),
    retry: false,
    staleTime: FRESH_MS,
  });
}
