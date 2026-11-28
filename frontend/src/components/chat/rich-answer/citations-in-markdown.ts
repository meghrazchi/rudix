// Tree transforms for rich answers (R05-12), run as a rehype plugin before
// react-markdown applies its element allowlist:
//
// - citation markers in text become `cite` elements carrying the citation
//   position (rendered as the existing chips), with the matching rule of
//   findCitationMarkers in chat-citations.ts; never inside code, pre or links;
// - h1/h2 map down to h3 and h5/h6 up to h4 (an answer has no page title);
// - an image becomes its alt text, so an answer never loads a remote URL.
//
// Markdown without raw HTML never produces a `cite` element, so a `cite` in
// the tree can only come from this transform.

import { findCitationMarkers } from "@/components/chat/chat-citations";

/** The parts of a hast tree this transform reads (structural, no hast dependency). */
export type HastText = { type: "text"; value: string };
export type HastElement = {
  type: "element";
  tagName: string;
  properties: Record<string, unknown>;
  children: HastNode[];
};
export type HastNode =
  | HastText
  | HastElement
  | { type: string; children?: HastNode[]; value?: string };
export type HastRoot = { type: "root"; children: HastNode[] };

export const CITATION_TAG = "cite";
export const CITATION_PROPERTY = "dataCitation";

const HEADING_MAP: Readonly<Record<string, string>> = {
  h1: "h3",
  h2: "h3",
  h5: "h4",
  h6: "h4",
};
// Markers stay text inside these: code is literal, and a chip (a button)
// inside a link would nest interactive content.
const NO_CITATION_PARENTS = new Set(["code", "pre", "a"]);

function isElement(node: HastNode): node is HastElement {
  return node.type === "element";
}

function citationElement(index: number): HastElement {
  return {
    type: "element",
    tagName: CITATION_TAG,
    properties: { [CITATION_PROPERTY]: String(index) },
    children: [],
  };
}

/** Text split around its citation markers; the text itself when it has none. */
export function splitCitationText(
  value: string,
  citationCount: number,
): HastNode[] {
  const markers = findCitationMarkers(value, citationCount);
  if (markers.length === 0) return [{ type: "text", value }];
  const parts: HastNode[] = [];
  let cursor = 0;
  for (const marker of markers) {
    if (marker.start > cursor) {
      parts.push({ type: "text", value: value.slice(cursor, marker.start) });
    }
    for (const index of marker.indices) parts.push(citationElement(index));
    cursor = marker.end;
  }
  if (cursor < value.length) {
    parts.push({ type: "text", value: value.slice(cursor) });
  }
  return parts;
}

function altText(element: HastElement): string {
  const alt = element.properties.alt;
  return typeof alt === "string" ? alt : "";
}

function transformChildren(
  parent: { children?: HastNode[] },
  citationCount: number,
  citationsAllowed: boolean,
): void {
  const children = parent.children;
  if (!children) return;
  const next: HastNode[] = [];
  for (const child of children) {
    if (child.type === "text" && typeof child.value === "string") {
      next.push(
        ...(citationsAllowed
          ? splitCitationText(child.value, citationCount)
          : [child]),
      );
      continue;
    }
    if (!isElement(child)) {
      next.push(child);
      continue;
    }
    if (child.tagName === "img") {
      const alt = altText(child);
      if (alt) next.push({ type: "text", value: alt });
      continue;
    }
    if (Object.hasOwn(HEADING_MAP, child.tagName)) {
      child.tagName = HEADING_MAP[child.tagName];
    }
    transformChildren(
      child,
      citationCount,
      citationsAllowed && !NO_CITATION_PARENTS.has(child.tagName),
    );
    next.push(child);
  }
  parent.children = next;
}

/** The rehype plugin; `citationCount` 0 turns marker conversion off. */
export function rehypeRichAnswer(options: { citationCount: number }) {
  const citationCount = Math.max(0, options.citationCount);
  return (tree: HastRoot): void => {
    transformChildren(tree, citationCount, citationCount > 0);
  };
}
