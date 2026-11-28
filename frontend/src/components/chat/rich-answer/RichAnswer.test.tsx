import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import RichAnswer from "@/components/chat/rich-answer/RichAnswer";
import { splitCitationText } from "@/components/chat/rich-answer/citations-in-markdown";
import { splitMarkdownBlocks } from "@/components/chat/rich-answer/markdown-blocks";
import { findCitationMarkers } from "@/components/chat/chat-citations";

describe("splitMarkdownBlocks", () => {
  it("splits at blank lines outside code fences", () => {
    const blocks = splitMarkdownBlocks(
      "Intro line\nsame paragraph\n\n- a\n- b\n\n\n```js\nconst a = 1;\n\nconst b = 2;\n```\nAfter",
    );
    expect(blocks.map((block) => block.source)).toEqual([
      "Intro line\nsame paragraph",
      "- a\n- b",
      "```js\nconst a = 1;\n\nconst b = 2;\n```",
      "After",
    ]);
    expect(blocks.every((block) => !block.openFence)).toBe(true);
  });

  it("starts a block at a fence that interrupts a paragraph", () => {
    expect(
      splitMarkdownBlocks("Run this:\n~~~\nls\n~~~").map((b) => b.source),
    ).toEqual(["Run this:", "~~~\nls\n~~~"]);
  });

  it("marks an unclosed fence and keeps its body", () => {
    const blocks = splitMarkdownBlocks("Text\n\n````\ncode\n```\nmore");
    expect(blocks).toHaveLength(2);
    expect(blocks[1]).toEqual({
      source: "````\ncode\n```\nmore",
      openFence: true,
      fenceBody: "code\n```\nmore",
    });
  });

  it("returns no blocks for empty text", () => {
    expect(splitMarkdownBlocks("")).toEqual([]);
    expect(splitMarkdownBlocks("\n\n  \n")).toEqual([]);
  });
});

describe("citation markers", () => {
  it("finds single, list and ordinal markers in range", () => {
    expect(findCitationMarkers("a [1] b [2,3] c [CIT-02]", 3)).toEqual([
      { start: 2, end: 5, indices: [0] },
      { start: 8, end: 13, indices: [1, 2] },
      { start: 16, end: 24, indices: [1] },
    ]);
    expect(findCitationMarkers("a [1]", 0)).toEqual([]);
    expect(findCitationMarkers("no brackets", 2)).toEqual([]);
  });

  it("splits text into text and citation elements", () => {
    expect(splitCitationText("x [1][2] y", 2)).toEqual([
      { type: "text", value: "x " },
      {
        type: "element",
        tagName: "cite",
        properties: { dataCitation: "0" },
        children: [],
      },
      {
        type: "element",
        tagName: "cite",
        properties: { dataCitation: "1" },
        children: [],
      },
      { type: "text", value: " y" },
    ]);
    expect(splitCitationText("plain", 2)).toEqual([
      { type: "text", value: "plain" },
    ]);
  });
});

describe("RichAnswer rendering", () => {
  it("renders lists, emphasis, code, quotes and rules", () => {
    const { container } = render(
      <RichAnswer
        text={
          "**Bold** and *em*.\n\n1. one\n2. two\n\n3. three\n\n> quote\n\n---\n\n```\npre text\n```"
        }
        className="text-sm"
      />,
    );
    expect(container.querySelector("strong")?.textContent).toBe("Bold");
    expect(container.querySelector("em")?.textContent).toBe("em");
    expect(container.querySelectorAll("ol li")).toHaveLength(3);
    // A list continued after a blank line keeps its numbering.
    expect(container.querySelectorAll("ol")[1]?.getAttribute("start")).toBe(
      "3",
    );
    expect(container.querySelector("blockquote")?.textContent).toContain(
      "quote",
    );
    expect(container.querySelector("hr")).not.toBeNull();
    expect(container.querySelector("pre")?.textContent).toBe("pre text\n");
    expect(container.firstElementChild?.className).toBe(
      "text-sm whitespace-normal",
    );
  });

  it("passes container attributes and the trailing node through", () => {
    render(
      <RichAnswer
        text="Hello"
        className=""
        containerProps={{ "data-testid": "answer", "aria-busy": true }}
        trailing={<span data-testid="caret" />}
      />,
    );
    expect(screen.getByTestId("answer")).toHaveAttribute("aria-busy", "true");
    expect(screen.getByTestId("caret")).toBeInTheDocument();
  });

  it("renders an unclosed fence as plain pre", () => {
    const { container } = render(
      <RichAnswer text={"Intro\n\n```js\nconst x = '<b>';"} className="" />,
    );
    const pre = container.querySelectorAll("pre");
    expect(pre).toHaveLength(1);
    expect(pre[0].textContent).toBe("const x = '<b>';");
    expect(container.querySelector("b")).toBeNull();
  });
});

describe("RichAnswer streaming", () => {
  it("keeps closed block DOM nodes across deltas and re-renders only the last", () => {
    const view = (text: string, streaming = true) => (
      <RichAnswer text={text} className="" streaming={streaming} />
    );
    const { container, rerender } = render(view("First block.\n\nSecond"));
    const firstParagraph = container.querySelector(
      '[data-answer-block="closed"] p',
    );
    expect(firstParagraph?.textContent).toBe("First block.");

    for (const text of [
      "First block.\n\nSecond block",
      "First block.\n\nSecond block.\n\nThird",
      "First block.\n\nSecond block.\n\nThird **bold**",
    ]) {
      rerender(view(text));
    }

    const blocks = container.querySelectorAll("[data-answer-block]");
    expect(blocks).toHaveLength(3);
    expect(blocks[0].querySelector("p")).toBe(firstParagraph);
    expect(blocks[2]).toHaveAttribute("data-answer-block", "open");
    expect(blocks[2].querySelector("strong")?.textContent).toBe("bold");

    rerender(view("First block.\n\nSecond block.\n\nThird **bold**.", false));
    expect(
      container.querySelectorAll('[data-answer-block="closed"]'),
    ).toHaveLength(3);
    expect(container.querySelector("p")).toBe(firstParagraph);
  });

  it("parses closed blocks once: a delta renders only the last block", () => {
    const renderCitation = vi.fn((index: number) => (
      <button type="button">{index + 1}</button>
    ));
    const view = (text: string) => (
      <RichAnswer
        text={text}
        className=""
        streaming
        citationCount={2}
        renderCitation={renderCitation}
      />
    );
    const { rerender } = render(view("Closed [1].\n\nOpen"));
    expect(renderCitation).toHaveBeenCalledTimes(1);
    rerender(view("Closed [1].\n\nOpen [2]"));
    rerender(view("Closed [1].\n\nOpen [2] more"));
    // Only the open block's chip renders again; the closed block's never does.
    expect(renderCitation.mock.calls.map(([index]) => index)).toEqual([
      0, 1, 1,
    ]);
  });
});
