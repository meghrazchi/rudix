"use client";

import { useCallback, useId } from "react";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import {
  passageQuery,
  type PassageRef,
} from "@/components/citations/passage-query";
import type { DocumentPassageResponse } from "@/lib/api/documents";

/** Characters of the source shown before and after the quote. */
const CONTEXT_CHARS = 280;

/** About one line of the narrow panel, to keep the place of text on its way. */
const CHARS_PER_LINE = 55;

export type CitedPassageProps = PassageRef & {
  /** The quote stored with the citation, shown when the source cannot be. */
  snippet?: string | null;
  /** The page stored with the citation, shown until the source answers. */
  page?: number | null;
};

const MARK_CLASS =
  "bg-app-accent-soft text-app-ink rounded box-decoration-clone px-0.5";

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
      <mark className={MARK_CLASS}>{quote}</mark>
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

/** The stored quote, at once and where it will stay when its context arrives. */
function LoadingPassage({
  start,
  end,
  snippet,
  page,
}: Pick<CitedPassageProps, "start" | "end" | "snippet" | "page">) {
  const t = useTranslations("chat.citationPreview.passage");
  const linesBefore = Math.ceil(
    Math.min(start ?? 0, CONTEXT_CHARS) / CHARS_PER_LINE,
  );
  const placeKnown = start != null && end != null;
  return (
    <div className="space-y-3" aria-busy="true">
      {page != null ? (
        <p className="text-app-ink-muted text-start text-xs">
          {t("page", { page })}
        </p>
      ) : null}
      {snippet ? (
        <blockquote
          dir="auto"
          className={`${placeKnown ? "border-app-accent" : "border-app-border"} text-app-ink border-s-2 ps-4 text-start text-sm leading-relaxed whitespace-pre-line`}
        >
          <SkeletonLines count={linesBefore} />
          {placeKnown ? (
            <mark className={MARK_CLASS}>{joinWrappedLines(snippet)}</mark>
          ) : (
            joinWrappedLines(snippet)
          )}
          <SkeletonLines count={placeKnown ? 2 : 0} />
        </blockquote>
      ) : (
        <SkeletonBlock rows={4} />
      )}
      {page != null ? (
        <div
          aria-hidden="true"
          className="bg-app-muted h-96 animate-pulse rounded-lg motion-reduce:animate-none"
        />
      ) : null}
    </div>
  );
}

/** Grey lines as high as the text that will take their place. */
function SkeletonLines({ count }: { count: number }) {
  return Array.from({ length: count }, (_, line) => (
    <span
      key={line}
      aria-hidden="true"
      className="flex h-[1.625em] items-center"
    >
      <span className="bg-app-muted h-2.5 w-full animate-pulse rounded motion-reduce:animate-none" />
    </span>
  ));
}

/** The cited passage in its text and, for a PDF, marked on its page. */
export function CitedPassageView({
  documentId,
  chunkId,
  start,
  end,
  snippet,
  page,
}: CitedPassageProps) {
  const t = useTranslations("chat.citationPreview.passage");
  const noteId = useId();
  const query = useQuery(passageQuery({ documentId, chunkId, start, end }));

  if (query.isPending) {
    return (
      <LoadingPassage start={start} end={end} snippet={snippet} page={page} />
    );
  }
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
