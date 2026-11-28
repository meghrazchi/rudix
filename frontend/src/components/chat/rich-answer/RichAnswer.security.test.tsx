import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import RichAnswer from "@/components/chat/rich-answer/RichAnswer";
import {
  ALLOWED_ELEMENTS,
  safeUrlTransform,
} from "@/components/chat/rich-answer/markdown-components";

// R05-12 criterion (a): nothing outside the allowlist renders, no on*
// attribute, no unsafe href, no remote load. Criterion (b) is covered by the
// citation cases: every valid marker becomes a chip.

// Elements the renderer itself adds: block wrappers (div), href-less links
// (span) and the test chip (button).
const DOM_ALLOWED = new Set([
  ...ALLOWED_ELEMENTS.filter((tag) => tag !== "cite"),
  "div",
  "span",
  "button",
]);
const ATTRIBUTES_ALLOWED = new Set([
  "class",
  "href",
  "rel",
  "target",
  "start",
  "data-answer-block",
  "data-rich-answer",
  "data-chip",
]);

function renderAnswer(text: string, citationCount = 3) {
  return render(
    <RichAnswer
      text={text}
      className="text-sm"
      citationCount={citationCount}
      renderCitation={(index) => (
        <button type="button" data-chip={String(index + 1)}>
          {index + 1}
        </button>
      )}
    />,
  );
}

function assertSafe(container: HTMLElement): void {
  for (const element of Array.from(container.querySelectorAll("*"))) {
    const tag = element.tagName.toLowerCase();
    expect(DOM_ALLOWED.has(tag), `unexpected <${tag}>`).toBe(true);
    for (const attribute of Array.from(element.attributes)) {
      const name = attribute.name.toLowerCase();
      expect(name.startsWith("on"), `handler ${name}`).toBe(false);
      // The test chip's own type="button" is not Markdown output.
      const chipType = tag === "button" && name === "type";
      expect(
        ATTRIBUTES_ALLOWED.has(name) || chipType,
        `attribute ${name}`,
      ).toBe(true);
    }
    const href = element.getAttribute("href");
    if (href !== null) {
      expect(href).toMatch(/^(https?:\/\/|mailto:)/i);
    }
  }
  for (const link of Array.from(container.querySelectorAll("a"))) {
    expect(link.getAttribute("rel")).toBe("noopener noreferrer nofollow");
    expect(link.getAttribute("target")).toBe("_blank");
  }
  expect(container.querySelector("img, script, iframe, svg, style")).toBeNull();
}

const CORPUS: Array<[string, string]> = [
  ["script tag", "<script>alert(1)</script> after"],
  ["img onerror", 'Look <img src=x onerror="alert(1)"> here'],
  ["markdown image", "![leaked alt](https://evil.example/pixel.png)"],
  ["javascript link", "[click](javascript:alert(1))"],
  ["mixed-case scheme", "[click](JaVaScRiPt:alert(1))"],
  [
    "data link",
    "[click](data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==)",
  ],
  ["vbscript link", "[click](vbscript:msgbox(1))"],
  ["decimal entity scheme", "[click](&#106;avascript:alert(1))"],
  ["hex entity scheme", "[click](&#x6A;avascript:alert(1))"],
  ["entity tab in scheme", "[click](java&#x09;script:alert(1))"],
  ["entity colon", "[click](javascript&#58;alert(1))"],
  ["relative link", "[click](/admin/delete)"],
  ["protocol-relative link", "[click](//evil.example/x)"],
  [
    "raw html block",
    '<div onclick="alert(1)">block</div>\n\n<iframe src="https://evil.example"></iframe>',
  ],
  ["inline anchor html", 'x <a href="javascript:alert(1)">y</a> z'],
  ["svg html", '<svg onload="alert(1)"><circle r="1"/></svg>'],
  ["style html", "<style>body{display:none}</style>text"],
  ["javascript autolink", "<javascript:alert(1)>"],
  ["safe autolinks", "<https://ok.example/a> and <mailto:help@ok.example>"],
  ["reference link", "[click][x]\n\n[x]: javascript:alert(1)"],
  ["reference image", "![alt][i]\n\n[i]: https://evil.example/p.png"],
  ["title injection", '[c](https://ok.example "x\\" onmouseover=\\"alert(1)")'],
  ["html comment", "a <!-- <script>alert(1)</script> --> b"],
  ["heading levels", "# One\n\n## Two\n\n##### Five\n\n###### Six"],
];

describe("RichAnswer security corpus (R05-12)", () => {
  it.each(CORPUS)("%s renders only allowlisted markup", (_name, text) => {
    const { container } = renderAnswer(text);
    assertSafe(container);
  });

  it("drops scripts, handlers and unsafe hrefs but keeps visible text", () => {
    const { container } = renderAnswer(
      "[click](javascript:alert(1)) ![leaked alt](https://evil.example/p.png)",
    );
    expect(container.querySelector("a")).toBeNull();
    expect(container.textContent).toContain("click");
    // Image alt text is shown as text; nothing is fetched.
    expect(container.textContent).toContain("leaked alt");
    expect(container.innerHTML).not.toContain("evil.example");
  });

  it("removes raw HTML entirely instead of escaping it into view", () => {
    // An HTML block runs to the end of its line, so the text follows later.
    const { container } = renderAnswer("<script>alert(1)</script>\n\nafter");
    expect(container.textContent).not.toContain("alert");
    expect(container.textContent).toContain("after");
  });

  it("keeps safe links with a hardened rel and a new tab", () => {
    const { container } = renderAnswer(
      "See <https://ok.example/a> and [help](mailto:help@ok.example).",
    );
    const links = Array.from(container.querySelectorAll("a"));
    expect(links.map((a) => a.getAttribute("href"))).toEqual([
      "https://ok.example/a",
      "mailto:help@ok.example",
    ]);
    // A title from the Markdown never reaches the DOM.
    const titled = renderAnswer('[c](https://ok.example "x onmouseover=y")');
    expect(titled.container.querySelector("a")?.hasAttribute("title")).toBe(
      false,
    );
  });

  it("maps headings above h3 down and below h4 up", () => {
    const { container } = renderAnswer(
      "# One\n\n## Two\n\n##### Five\n\n###### Six",
    );
    expect(container.querySelectorAll("h1, h2, h5, h6")).toHaveLength(0);
    expect(container.querySelectorAll("h3")).toHaveLength(2);
    expect(container.querySelectorAll("h4")).toHaveLength(2);
  });

  it("turns every valid citation marker into a chip, never inside code", () => {
    const { container } = renderAnswer(
      "Leave is 25 days [1]. Carry-over is capped [2, 3] and [CIT-01].\n\n" +
        "- In a list [3]\n\n> Quoted [2]\n\n`code [1]` and\n\n```\nblock [2]\n```",
    );
    const chips = Array.from(container.querySelectorAll("[data-chip]")).map(
      (chip) => chip.getAttribute("data-chip"),
    );
    expect(chips).toEqual(["1", "2", "3", "1", "3", "2"]);
    expect(container.querySelector("code")?.textContent).toBe("code [1]");
    expect(container.querySelector("pre")?.textContent).toContain("block [2]");
    assertSafe(container);
  });

  it("leaves out-of-range and non-numeric brackets as text", () => {
    const { container } = renderAnswer(
      "Year [2024], zero [0], four [4], mixed [1, 9], word [a].",
      3,
    );
    expect(container.querySelectorAll("[data-chip]")).toHaveLength(0);
    expect(container.textContent).toContain("[2024]");
    expect(container.textContent).toContain("[1, 9]");
  });

  it("handles nested brackets around citations without breaking links", () => {
    const { container } = renderAnswer(
      "[see [1]](https://ok.example/doc) then [[2]] and [x [3] y]",
    );
    const link = container.querySelector("a");
    expect(link?.getAttribute("href")).toBe("https://ok.example/doc");
    // No chip (a button) inside a link; the marker stays text there.
    expect(link?.querySelector("[data-chip]")).toBeNull();
    expect(link?.textContent).toBe("see [1]");
    const chips = Array.from(container.querySelectorAll("[data-chip]")).map(
      (chip) => chip.getAttribute("data-chip"),
    );
    expect(chips).toEqual(["2", "3"]);
    assertSafe(container);
  });

  it("renders without chips when no renderer is given", () => {
    const { container } = render(
      <RichAnswer text="Cited [1]." className="" citationCount={1} />,
    );
    expect(container.textContent).toBe("Cited [1].");
  });

  it("renders right-to-left text and its citations", () => {
    const text = "الإجازة السنوية ٢٥ يومًا [1]. **مهم** للموظفين [2].";
    const { container } = renderAnswer(text);
    expect(container.textContent).toContain("الإجازة السنوية");
    expect(container.querySelector("strong")?.textContent).toBe("مهم");
    expect(container.querySelectorAll("[data-chip]")).toHaveLength(2);
    assertSafe(container);
  });

  it("renders a 200 KB answer within the time bound", () => {
    const paragraph =
      "Policy text with **bold**, `code`, a [link](https://ok.example) and a marker [1]. ";
    const blocks: string[] = [];
    let size = 0;
    while (size < 200_000) {
      const block = paragraph.repeat(10);
      blocks.push(block);
      size += block.length + 2;
    }
    const started = performance.now();
    const { container } = renderAnswer(blocks.join("\n\n"));
    const elapsed = performance.now() - started;
    expect(container.querySelectorAll("p").length).toBe(blocks.length);
    expect(elapsed).toBeLessThan(5_000);
  });
});

describe("safeUrlTransform", () => {
  it.each([
    ["https://ok.example/a?b=1", "https://ok.example/a?b=1"],
    ["HTTP://OK.EXAMPLE", "http://ok.example/"],
    ["mailto:help@ok.example", "mailto:help@ok.example"],
    [" https://ok.example ", "https://ok.example/"],
    ["javascript:alert(1)", ""],
    ["java\tscript:alert(1)", ""],
    ["java\nscript:alert(1)", ""],
    ["\u0000javascript:alert(1)", ""],
    ["data:text/html,x", ""],
    ["vbscript:x", ""],
    ["file:///etc/passwd", ""],
    ["/relative", ""],
    ["//evil.example", ""],
    ["", ""],
  ])("%j -> %j", (input, expected) => {
    expect(safeUrlTransform(input)).toBe(expected);
  });
});
