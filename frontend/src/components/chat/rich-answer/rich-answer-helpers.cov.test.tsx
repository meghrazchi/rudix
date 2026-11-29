import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  CITATION_PROPERTY,
  CITATION_TAG,
  rehypeRichAnswer,
  type HastElement,
  type HastRoot,
} from "@/components/chat/rich-answer/citations-in-markdown";
import { createMarkdownComponents } from "@/components/chat/rich-answer/markdown-components";

function el(
  tagName: string,
  children: HastElement["children"] = [],
  properties: Record<string, unknown> = {},
): HastElement {
  return { type: "element", tagName, properties, children };
}

describe("rehypeRichAnswer", () => {
  it("keeps markers as text when citations are off", () => {
    const tree: HastRoot = {
      type: "root",
      children: [el("p", [{ type: "text", value: "Fact [1]." }])],
    };
    rehypeRichAnswer({ citationCount: 0 })(tree);
    const p = tree.children[0] as HastElement;
    expect(p.children).toEqual([{ type: "text", value: "Fact [1]." }]);
  });

  it("clamps a negative citation count to off", () => {
    const tree: HastRoot = {
      type: "root",
      children: [el("p", [{ type: "text", value: "Fact [1]." }])],
    };
    rehypeRichAnswer({ citationCount: -3 })(tree);
    expect((tree.children[0] as HastElement).children).toHaveLength(1);
  });

  it("splits markers into cite elements with zero-based positions", () => {
    const tree: HastRoot = {
      type: "root",
      children: [el("p", [{ type: "text", value: "A [1] and B [2]!" }])],
    };
    rehypeRichAnswer({ citationCount: 2 })(tree);
    const children = (tree.children[0] as HastElement).children;
    const cites = children.filter(
      (c): c is HastElement => c.type === "element",
    );
    expect(cites.map((c) => c.tagName)).toEqual([CITATION_TAG, CITATION_TAG]);
    expect(cites.map((c) => c.properties[CITATION_PROPERTY])).toEqual([
      "0",
      "1",
    ]);
  });

  it("passes non-text, non-element nodes through untouched", () => {
    const comment = { type: "comment", value: "[1]" };
    const tree: HastRoot = {
      type: "root",
      children: [comment, el("p", [{ type: "text", value: "x" }])],
    };
    rehypeRichAnswer({ citationCount: 1 })(tree);
    expect(tree.children[0]).toBe(comment);
  });

  it("does not convert markers inside code, pre or links", () => {
    const tree: HastRoot = {
      type: "root",
      children: [
        el("p", [
          el("code", [{ type: "text", value: "[1]" }]),
          el("a", [{ type: "text", value: "[1]" }]),
        ]),
        el("pre", [el("code", [{ type: "text", value: "[1]" }])]),
      ],
    };
    rehypeRichAnswer({ citationCount: 1 })(tree);
    expect(JSON.stringify(tree)).not.toContain(CITATION_TAG);
  });

  it("remaps headings, replaces images with alt text and drops empty alt", () => {
    const tree: HastRoot = {
      type: "root",
      children: [
        el("h1"),
        el("h2"),
        el("h5"),
        el("h6"),
        el("h3"),
        el("p", [
          el("img", [], { alt: "diagram" }),
          el("img", [], { alt: 5 }),
          el("img"),
        ]),
        el("toString"),
      ],
    };
    rehypeRichAnswer({ citationCount: 1 })(tree);
    expect(
      tree.children.slice(0, 5).map((c) => (c as HastElement).tagName),
    ).toEqual(["h3", "h3", "h4", "h4", "h3"]);
    expect((tree.children[5] as HastElement).children).toEqual([
      { type: "text", value: "diagram" },
    ]);
    expect((tree.children[6] as HastElement).tagName).toBe("toString");
  });

  it("tolerates a tree with no children array", () => {
    const tree = { type: "root" } as unknown as HastRoot;
    expect(() => rehypeRichAnswer({ citationCount: 1 })(tree)).not.toThrow();
  });
});

describe("createMarkdownComponents", () => {
  const withChip = createMarkdownComponents((i) => (
    <span data-testid="chip">chip-{i}</span>
  ));
  const bare = createMarkdownComponents(undefined);

  function renderComponent(
    components: ReturnType<typeof createMarkdownComponents>,
    key: string,
    props: Record<string, unknown> = {},
  ) {
    const Component = (components as Record<string, unknown>)[key] as (
      p: Record<string, unknown>,
    ) => unknown;
    return render(<>{Component(props) as never}</>);
  }

  it("renders br and del elements", () => {
    const br = renderComponent(withChip, "br");
    expect(br.container.querySelector("br")).not.toBeNull();
    const del = renderComponent(withChip, "del", { children: "gone" });
    expect(del.container.querySelector("del")).toHaveTextContent("gone");
  });

  it("renders the simple text containers", () => {
    for (const [key, tag] of [
      ["p", "p"],
      ["strong", "strong"],
      ["em", "em"],
      ["code", "code"],
      ["pre", "pre"],
      ["blockquote", "blockquote"],
      ["ul", "ul"],
      ["li", "li"],
      ["h3", "h3"],
      ["h4", "h4"],
    ] as const) {
      const { container } = renderComponent(withChip, key, {
        children: "text",
      });
      expect(container.querySelector(tag)).toHaveTextContent("text");
    }
    expect(
      renderComponent(withChip, "hr").container.querySelector("hr"),
    ).not.toBeNull();
  });

  it("only passes a numeric list start", () => {
    expect(
      renderComponent(withChip, "ol", { children: "x", start: 3 })
        .container.querySelector("ol")
        ?.getAttribute("start"),
    ).toBe("3");
    expect(
      renderComponent(withChip, "ol", { children: "x", start: "3" })
        .container.querySelector("ol")
        ?.hasAttribute("start"),
    ).toBe(false);
  });

  it("renders links with rel and target, or a bare span without href", () => {
    const link = renderComponent(withChip, "a", {
      children: "docs",
      href: "https://example.com/",
    });
    const anchor = link.container.querySelector("a");
    expect(anchor).toHaveAttribute("href", "https://example.com/");
    expect(anchor).toHaveAttribute("rel", "noopener noreferrer nofollow");
    expect(anchor).toHaveAttribute("target", "_blank");
    const bareLink = renderComponent(withChip, "a", {
      children: "plain",
      href: "",
    });
    expect(bareLink.container.querySelector("a")).toBeNull();
    expect(bareLink.container.querySelector("span")).toHaveTextContent("plain");
  });

  it("renders a chip for a valid citation node", () => {
    renderComponent(withChip, CITATION_TAG, {
      node: { properties: { [CITATION_PROPERTY]: "2" } },
    });
    expect(screen.getByTestId("chip")).toHaveTextContent("chip-2");
  });

  it("renders a bracketed one-based marker without a chip renderer", () => {
    const { container } = renderComponent(bare, CITATION_TAG, {
      node: { properties: { [CITATION_PROPERTY]: "0" } },
    });
    expect(container).toHaveTextContent("[1]");
  });

  it("renders nothing for a missing or invalid citation index", () => {
    for (const node of [
      undefined,
      {},
      { properties: {} },
      { properties: { [CITATION_PROPERTY]: "abc" } },
      { properties: { [CITATION_PROPERTY]: "-1" } },
    ]) {
      const { container, unmount } = renderComponent(withChip, CITATION_TAG, {
        node,
      });
      expect(container).toBeEmptyDOMElement();
      unmount();
    }
  });
});
