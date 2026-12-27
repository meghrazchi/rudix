"use client";

import { useCallback, useId } from "react";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import {
  getDocumentPassage,
  type DocumentPassageResponse,
} from "@/lib/api/documents";
import { queryKeys } from "@/lib/api/query";

/** Characters of the source shown before and after the quote. */
const CONTEXT_CHARS = 280;

export type CitedPassageProps = {
  documentId: string;
  chunkId: string;
  /** The citation's offsets in its chunk; null when the exact place is not known. */
  start?: number | null;
  end?: number | null;
  /** The quote stored with the citation, shown when the source cannot be. */
  snippet?: string | null;
};

type PassagePage = DocumentPassageResponse["pages"][number];

/** `text` without the line breaks a page layout made, same length. */
function joinWrappedLines(text: string): string {
  return text.replace(/([^\n|])\n(?=[^\n|*•-])/g, "$1 ");
}

/** Offsets of the server count characters; JavaScript strings count UTF-16 units. */
function splitAt(text: string, start: number, end: number) {
  const chars = Array.from(joinWrappedLines(text));
  const from = Math.max(0, start - CONTEXT_CHARS);
  const to = Math.min(chars.length, end + CONTEXT_CHARS);
  return {
    before: (from > 0 ? "… " : "") + chars.slice(from, start).join(""),
    quote: chars.slice(start, end).join(""),
    after: chars.slice(end, to).join("") + (to < chars.length ? " …" : ""),
  };
}

export function PassageQuote({ text }: { text: string }) {
  return (
    <blockquote
      dir="auto"
      className="border-app-border text-app-ink border-s-2 ps-4 text-start text-sm leading-relaxed whitespace-pre-line"
    >
      {joinWrappedLines(text)}
    </blockquote>
  );
}

function PassageText({ passage }: { passage: DocumentPassageResponse }) {
  const { highlight_start: start, highlight_end: end } = passage;
  if (start == null || end == null) return <PassageQuote text={passage.text} />;
  const { before, quote, after } = splitAt(passage.text, start, end);
  return (
    <blockquote
      dir="auto"
      className="border-app-accent text-app-ink-muted border-s-2 ps-4 text-start text-sm leading-relaxed whitespace-pre-line"
    >
      {before}
      <mark className="bg-app-accent-soft text-app-ink rounded box-decoration-clone px-0.5">
        {quote}
      </mark>
      {after}
    </blockquote>
  );
}

function PageView({
  page,
  filename,
  describedBy,
}: {
  page: PassagePage & { image: string };
  filename: string;
  describedBy: string;
}) {
  const t = useTranslations("chat.citationPreview.passage");
  const label = t("pageImage", { page: page.page_number, filename });
  // Scroll the page itself, not the panel around it, to the first mark.
  const showMark = useCallback((frame: HTMLDivElement | null) => {
    const mark = frame?.querySelector<HTMLElement>("[data-passage-mark]");
    if (!frame || !mark) return;
    frame.scrollTop = mark.offsetTop - frame.clientHeight / 3;
    frame.scrollLeft =
      mark.offsetLeft + mark.offsetWidth / 2 - frame.clientWidth / 2;
  }, []);
  return (
    <div
      ref={showMark}
      role="region"
      aria-label={label}
      aria-describedby={describedBy}
      // A scrollable area must be reachable with the keyboard.
      tabIndex={0}
      dir="ltr"
      className="app-focus border-app-border relative max-h-96 overflow-auto rounded-lg border"
    >
      <div
        className="relative w-full min-w-[36rem]"
        style={{ aspectRatio: `${page.width} / ${page.height}` }}
      >
        {/* A data URL made for this view: nothing for next/image to optimize. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={page.image} alt={label} className="h-full w-full" />
        {page.boxes.map(([x0, y0, x1, y1]) => (
          <span
            key={`${x0}:${y0}:${x1}:${y1}`}
            data-passage-mark
            aria-hidden="true"
            className="bg-app-accent/25 absolute rounded-sm mix-blend-multiply"
            style={{
              left: `${x0 * 100}%`,
              top: `${y0 * 100}%`,
              width: `${(x1 - x0) * 100}%`,
              height: `${(y1 - y0) * 100}%`,
            }}
          />
        ))}
      </div>
    </div>
  );
}

/** The cited passage in its text and, for a PDF, marked on its page. */
export function CitedPassageView({
  documentId,
  chunkId,
  start,
  end,
  snippet,
}: CitedPassageProps) {
  const t = useTranslations("chat.citationPreview.passage");
  const noteId = useId();
  const query = useQuery({
    queryKey: queryKeys.documents.passage(documentId, chunkId, start, end),
    queryFn: ({ signal }) =>
      getDocumentPassage(documentId, chunkId, { start, end, signal }),
    retry: false,
  });

  if (query.isPending) return <SkeletonBlock rows={4} />;
  if (query.isError) {
    return (
      <div className="space-y-2">
        {snippet ? <PassageQuote text={snippet} /> : null}
        <p className="text-app-ink-muted text-xs">{t("failed")}</p>
      </div>
    );
  }

  const passage = query.data;
  const place =
    passage.page_number != null
      ? passage.page_count
        ? t("pageOf", { page: passage.page_number, total: passage.page_count })
        : t("page", { page: passage.page_number })
      : passage.section;
  const drawn = passage.pages.filter(
    (page): page is PassagePage & { image: string } => page.image != null,
  );
  const note =
    passage.highlight_start == null
      ? t("placeUnknown")
      : passage.pages.length === 0
        ? null
        : drawn.length === 0
          ? t("pageUnavailable")
          : t(`mark.${passage.page_mark}`);

  return (
    <div className="space-y-3">
      {place ? (
        <p dir="auto" className="text-app-ink-muted text-start text-xs">
          {place}
        </p>
      ) : null}
      <PassageText passage={passage} />
      {note ? (
        <p id={noteId} className="text-app-ink-muted text-xs">
          {note}
        </p>
      ) : null}
      {drawn.map((page) => (
        <PageView
          key={page.page_number}
          page={page}
          filename={passage.filename}
          describedBy={noteId}
        />
      ))}
    </div>
  );
}
