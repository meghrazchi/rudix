import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  type RefObject,
  type SyntheticEvent,
} from "react";

import { useQueryClient } from "@tanstack/react-query";

import { preloadCitedPassage } from "@/components/citations/CitedPassage";
import { passageQuery } from "@/components/citations/passage-query";
import type { ChatCitationResponse } from "@/lib/api/chat";

/** Resting this long on a source is a sign that it will be opened. */
const PRELOAD_DELAY_MS = 120;
const LINK_SELECTOR = "[data-citation-number]";

function numberOf(target: EventTarget): number | null {
  const link = (target as Element).closest<HTMLElement>(LINK_SELECTOR);
  return link ? Number(link.dataset.citationNumber) : null;
}

/** Sets `attribute` on every number and source row of one citation. */
function mark(
  root: HTMLElement | null,
  attribute: "data-linked" | "data-open",
  number: number | null,
): void {
  root?.querySelectorAll<HTMLElement>(LINK_SELECTOR).forEach((element) => {
    element.toggleAttribute(
      attribute,
      Number(element.dataset.citationNumber) === number,
    );
  });
}

/**
 * Ties the numbers in an answer to the sources below it, both ways: pointing
 * at one, or reaching it with the keyboard, marks the other, and the source
 * that is open stays marked. The marks are attributes set on the elements, so
 * moving the pointer renders nothing. Resting on a source loads its passage.
 */
export function useCitationLinks(
  rootRef: RefObject<HTMLElement | null>,
  citations: ChatCitationResponse[],
  openNumber: number | null,
) {
  const queryClient = useQueryClient();
  const timerRef = useRef<number | undefined>(undefined);

  // Without dependencies: rows and numbers that appear later are marked too.
  useLayoutEffect(() => mark(rootRef.current, "data-open", openNumber));
  useEffect(() => {
    if (citations.length > 0) preloadCitedPassage();
  }, [citations]);
  useEffect(() => () => window.clearTimeout(timerRef.current), []);

  const onEnter = useCallback(
    (event: SyntheticEvent) => {
      const number = numberOf(event.target);
      window.clearTimeout(timerRef.current);
      mark(rootRef.current, "data-linked", number);
      const citation = number === null ? null : citations[number - 1];
      if (!citation?.chunk_id) return;
      const { document_id, chunk_id, start_offset, end_offset } = citation;
      timerRef.current = window.setTimeout(() => {
        void queryClient.prefetchQuery(
          passageQuery({
            documentId: document_id,
            chunkId: chunk_id,
            start: start_offset,
            end: end_offset,
          }),
        );
      }, PRELOAD_DELAY_MS);
    },
    [citations, queryClient, rootRef],
  );
  const onLeave = useCallback(() => {
    window.clearTimeout(timerRef.current);
    mark(rootRef.current, "data-linked", null);
  }, [rootRef]);

  return {
    onPointerOver: onEnter,
    onPointerLeave: onLeave,
    onFocus: onEnter,
    onBlur: onLeave,
  };
}
