import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  renderChunkCitationExcerpt,
  renderCitationExcerpt,
} from "@/components/chat/citation-excerpts";

function mount(element: React.ReactElement | null) {
  expect(element).not.toBeNull();
  return render(element as React.ReactElement);
}

describe("renderCitationExcerpt", () => {
  it.each([undefined, null, ""])("renders nothing for %j", (value) => {
    expect(renderCitationExcerpt(value, { label: "Excerpt" })).toBeNull();
  });

  it("renders a single-sentence excerpt with a highlighted phrase", () => {
    const { container } = mount(
      renderCitationExcerpt(
        "Employees   accrue twenty days of paid annual leave each calendar year",
        { label: "Evidence" },
      ),
    );
    expect(screen.getByText("Evidence")).toBeInTheDocument();
    const mark = container.querySelector("mark");
    expect(mark?.textContent?.length).toBeGreaterThan(0);
    // whitespace is normalised before the excerpt is built
    expect(container.textContent).toContain(
      "Employees accrue twenty days of paid annual leave each calendar year",
    );
    expect(container.firstElementChild).toHaveClass("ps-4");
  });

  it("surrounds the highlighted sentence with context in multi-sentence text", () => {
    const { container } = mount(
      renderCitationExcerpt(
        "Intro sentence here. The policy applies to all staff members worldwide. Closing remark follows.",
        { label: "Evidence", compact: true },
      ),
    );
    expect(container.firstElementChild).toHaveClass("ps-3");
    expect(container.querySelector("p.text-xs")).not.toBeNull();
    expect(container.textContent).toContain("Intro sentence here.");
    expect(container.textContent).toContain("Closing remark follows.");
    expect(container.querySelector("mark")).not.toBeNull();
  });

  it("keeps a very short excerpt entirely highlighted", () => {
    const { container } = mount(
      renderCitationExcerpt("Short text", { label: "Evidence" }),
    );
    expect(container.querySelector("mark")?.textContent).toBe("Short text");
  });
});

const chunk = (text: string | null) =>
  ({ chunk_id: "c1", text }) as unknown as Parameters<
    typeof renderChunkCitationExcerpt
  >[0];

describe("renderChunkCitationExcerpt", () => {
  it("renders nothing without chunk text or with blank text", () => {
    expect(renderChunkCitationExcerpt(null, "x", "L")).toBeNull();
    expect(renderChunkCitationExcerpt(chunk(null), "x", "L")).toBeNull();
    expect(renderChunkCitationExcerpt(chunk("   \n "), "x", "L")).toBeNull();
  });

  it("highlights the snippet found in the chunk with context on both sides", () => {
    const { container } = mount(
      renderChunkCitationExcerpt(
        chunk("Start of chunk. The   key   fact is here. End of chunk."),
        "the key fact is here.",
        "Source",
      ),
    );
    expect(screen.getByText("Source")).toBeInTheDocument();
    expect(container.querySelector("mark")?.textContent).toBe(
      "The key fact is here.",
    );
    expect(container.textContent).toContain("Start of chunk.");
    expect(container.textContent).toContain("End of chunk.");
  });

  it("omits the leading context when the snippet starts the chunk", () => {
    const { container } = mount(
      renderChunkCitationExcerpt(
        chunk("Snippet at start. And the rest."),
        "Snippet at start.",
        "L",
      ),
    );
    expect(container.querySelector("mark")?.textContent).toBe(
      "Snippet at start.",
    );
    expect(container.textContent).toContain("And the rest.");
  });

  it("highlights the snippet itself when it is not part of the chunk", () => {
    const { container } = mount(
      renderChunkCitationExcerpt(chunk("Chunk body only."), "unrelated", "L"),
    );
    expect(container.querySelector("mark")?.textContent).toBe("unrelated");
    expect(container.textContent).toContain("Chunk body only.");
  });

  it("shows the whole chunk as context when there is no snippet", () => {
    const { container } = mount(
      renderChunkCitationExcerpt(chunk("Whole chunk text."), null, "L"),
    );
    expect(container.querySelector("mark")?.textContent).toBe("");
    expect(container.textContent).toContain("Whole chunk text.");
  });

  it("trims long chunks to a window around the snippet", () => {
    const filler = "word ".repeat(300);
    const text = `${filler}TARGET phrase here ${filler}`;
    const { container } = mount(
      renderChunkCitationExcerpt(chunk(text), "target phrase here", "L"),
    );
    expect(container.querySelector("mark")?.textContent).toBe(
      "TARGET phrase here",
    );
    expect((container.textContent ?? "").length).toBeLessThan(text.length);
  });

  it("trims long chunks around the centre when the snippet is absent or unmatched", () => {
    const text = "alpha ".repeat(400);
    const withSnippet = mount(
      renderChunkCitationExcerpt(chunk(text), "nowhere to be found", "L"),
    );
    expect(withSnippet.container.querySelector("mark")?.textContent).toBe(
      "nowhere to be found",
    );
    withSnippet.unmount();

    const noSnippet = mount(renderChunkCitationExcerpt(chunk(text), "", "L"));
    const highlighted = noSnippet.container.querySelector("mark")?.textContent;
    expect(highlighted && highlighted.length).toBeGreaterThan(100);
    expect((noSnippet.container.textContent ?? "").length).toBeLessThan(
      text.length,
    );
  });
});
