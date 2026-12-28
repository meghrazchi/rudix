// Rich answer renderer (R05-12). Loaded on demand through AnswerText; never
// import it statically from a route, or react-markdown joins the first load.
//
// Safety: react-markdown with skipHtml and no raw-HTML plugin, an element
// allowlist (unwrapDisallowed), images reduced to their alt text, links
// limited to http, https and mailto (rel noopener noreferrer nofollow, new
// tab), and renderers that pass no attribute from the tree to the DOM.
//
// Streaming: the text is split into blocks; closed blocks are memoised, so a
// delta re-parses only the last block. The streamed-text store (R05-11)
// commits at most once per animation frame, so the last block is parsed at
// most once per frame. A code fence that is still open renders as plain pre.

import { memo, useMemo } from "react";
import type { HTMLAttributes, ReactNode } from "react";

import Markdown from "react-markdown";

import { rehypeRichAnswer } from "@/components/chat/rich-answer/citations-in-markdown";
import {
  ALLOWED_ELEMENTS,
  createMarkdownComponents,
  safeUrlTransform,
} from "@/components/chat/rich-answer/markdown-components";
import { splitMarkdownBlocks } from "@/components/chat/rich-answer/markdown-blocks";
import { withSourceTokens } from "@/components/chat/rich-answer/source-tokens";
import type { SentenceSourceResponse } from "@/lib/api/chat";

export type RichAnswerProps = {
  text: string;
  /** Typography shared with the plain renderer (no white-space utility). */
  className: string;
  /** True while the answer is still arriving. */
  streaming?: boolean;
  citationCount?: number;
  /**
   * Which sentence rests on which citation. With a list, only it makes chips;
   * without one (`null`, older answers) the "[n]" markers in the text do.
   */
  sources?: SentenceSourceResponse[] | null;
  /** Chip for a zero-based citation position; keep it stable (useCallback). */
  renderCitation?: (index: number) => ReactNode;
  /** Attributes for the container (test ids, aria-busy). */
  containerProps?: HTMLAttributes<HTMLDivElement> &
    Record<`data-${string}`, string | undefined>;
  /** Rendered after the blocks, e.g. the streaming caret. */
  trailing?: ReactNode;
};

type BlockProps = {
  source: string;
  citationCount: number;
  tokens: boolean;
  renderCitation: RichAnswerProps["renderCitation"];
};

const MarkdownBlock = memo(function MarkdownBlock({
  source,
  citationCount,
  tokens,
  renderCitation,
}: BlockProps) {
  const components = useMemo(
    () => createMarkdownComponents(renderCitation),
    [renderCitation],
  );
  const rehypePlugins = useMemo(
    () => [[rehypeRichAnswer, { citationCount, tokens }] as const],
    [citationCount, tokens],
  );
  return (
    <Markdown
      skipHtml
      allowedElements={ALLOWED_ELEMENTS}
      unwrapDisallowed
      urlTransform={safeUrlTransform}
      components={components}
      // The plugin's own tree types are structural; unified's are not needed.
      rehypePlugins={rehypePlugins as never}
    >
      {source}
    </Markdown>
  );
});

function OpenFence({ body }: { body: string }) {
  return (
    <pre className="bg-app-surface mb-3 overflow-x-auto rounded-lg p-3 font-mono text-sm leading-normal whitespace-pre last:mb-0">
      {body}
    </pre>
  );
}

export default function RichAnswer({
  text,
  className,
  streaming = false,
  citationCount = 0,
  sources = null,
  renderCitation,
  containerProps,
  trailing,
}: RichAnswerProps) {
  const blocks = useMemo(
    () =>
      splitMarkdownBlocks(
        sources ? withSourceTokens(text, sources, citationCount) : text,
      ),
    [text, sources, citationCount],
  );

  return (
    <div
      {...containerProps}
      className={`${className} whitespace-normal`}
      data-rich-answer="true"
    >
      {blocks.map((block, index) => {
        const closed = !streaming || index < blocks.length - 1;
        return (
          <div
            key={index}
            data-answer-block={closed ? "closed" : "open"}
            className="mb-3 last:mb-0"
          >
            {block.openFence ? (
              <OpenFence body={block.fenceBody} />
            ) : (
              <MarkdownBlock
                source={block.source}
                citationCount={citationCount}
                tokens={sources !== null}
                renderCitation={renderCitation}
              />
            )}
          </div>
        );
      })}
      {trailing}
    </div>
  );
}
