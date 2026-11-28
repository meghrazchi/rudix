// Element allowlist, URL policy and element renderers for rich answers
// (R05-12). Every renderer builds its element from explicit props only, so no
// attribute from the Markdown tree reaches the DOM except a checked href and a
// list start number.

import type { JSX, ReactNode } from "react";

import type { Components, ExtraProps } from "react-markdown";

import {
  CITATION_PROPERTY,
  CITATION_TAG,
} from "@/components/chat/rich-answer/citations-in-markdown";

/** Elements a rich answer may contain (plus the internal citation element). */
export const ALLOWED_ELEMENTS: readonly string[] = Object.freeze([
  "p",
  "br",
  "strong",
  "em",
  "del",
  "code",
  "pre",
  "blockquote",
  "ul",
  "ol",
  "li",
  "a",
  "hr",
  "h3",
  "h4",
  CITATION_TAG,
]);

const SAFE_PROTOCOLS = new Set(["http:", "https:", "mailto:"]);

/**
 * Keeps an absolute http, https or mailto URL; anything else (relative,
 * javascript:, data:, vbscript:, entity-encoded or whitespace-split schemes,
 * unparsable) becomes "" and the link renders without an href.
 */
export function safeUrlTransform(url: string): string {
  try {
    const parsed = new URL(url.trim());
    return SAFE_PROTOCOLS.has(parsed.protocol) ? parsed.href : "";
  } catch {
    return "";
  }
}

export const LINK_REL = "noopener noreferrer nofollow";

type Props<T extends keyof JSX.IntrinsicElements> = JSX.IntrinsicElements[T] &
  ExtraProps;

function citationIndex(node: ExtraProps["node"]): number | null {
  const raw = node?.properties?.[CITATION_PROPERTY];
  const parsed = Number.parseInt(String(raw ?? ""), 10);
  return Number.isInteger(parsed) && parsed >= 0 ? parsed : null;
}

/**
 * Renderers for the allowlisted elements. `renderCitation` returns the chip
 * for a zero-based citation position; without it a marker renders as text.
 */
export function createMarkdownComponents(
  renderCitation: ((index: number) => ReactNode) | undefined,
): Components {
  return {
    p: ({ children }: Props<"p">) => (
      <p className="mb-3 whitespace-pre-line last:mb-0">{children}</p>
    ),
    br: () => <br />,
    strong: ({ children }: Props<"strong">) => (
      <strong className="font-semibold text-[#1b1b24]">{children}</strong>
    ),
    em: ({ children }: Props<"em">) => <em>{children}</em>,
    del: ({ children }: Props<"del">) => <del>{children}</del>,
    code: ({ children }: Props<"code">) => (
      <code className="rounded bg-[#f0ecf9] px-1 py-0.5 font-mono text-[0.9em]">
        {children}
      </code>
    ),
    pre: ({ children }: Props<"pre">) => (
      <pre className="mb-3 overflow-x-auto rounded-lg bg-[#f5f3fb] p-3 font-mono text-sm leading-normal whitespace-pre last:mb-0 [&>code]:bg-transparent [&>code]:p-0">
        {children}
      </pre>
    ),
    blockquote: ({ children }: Props<"blockquote">) => (
      <blockquote className="mb-3 border-s-4 border-[#d7d4e8] ps-3 text-[#464555] last:mb-0">
        {children}
      </blockquote>
    ),
    ul: ({ children }: Props<"ul">) => (
      <ul className="mb-3 list-disc space-y-1 ps-6 last:mb-0">{children}</ul>
    ),
    ol: ({ children, start }: Props<"ol">) => (
      <ol
        className="mb-3 list-decimal space-y-1 ps-6 last:mb-0"
        start={typeof start === "number" ? start : undefined}
      >
        {children}
      </ol>
    ),
    li: ({ children }: Props<"li">) => <li>{children}</li>,
    a: ({ children, href }: Props<"a">) =>
      href ? (
        <a
          href={href}
          rel={LINK_REL}
          target="_blank"
          className="font-medium text-[#3525cd] underline underline-offset-2"
        >
          {children}
        </a>
      ) : (
        <span>{children}</span>
      ),
    hr: () => <hr className="my-3 border-[#e4e1ee]" />,
    h3: ({ children }: Props<"h3">) => (
      <h3 className="mb-2 text-[1.05em] font-semibold text-[#1b1b24]">
        {children}
      </h3>
    ),
    h4: ({ children }: Props<"h4">) => (
      <h4 className="mb-2 font-semibold text-[#1b1b24]">{children}</h4>
    ),
    [CITATION_TAG]: ({ node }: Props<"cite">) => {
      const index = citationIndex(node);
      if (index === null) return null;
      return renderCitation ? renderCitation(index) : `[${index + 1}]`;
    },
  };
}
