import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  CitedPassage,
  preloadCitedPassage,
} from "@/components/citations/CitedPassage";
import {
  getDocumentPassage,
  type DocumentPassageResponse,
} from "@/lib/api/documents";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/documents", () => ({ getDocumentPassage: vi.fn() }));

const passageOf = vi.mocked(getDocumentPassage);
const TEXT = "Trains are booked\nby the office. Hotels cost 120 euros.";

function passage(
  over: Partial<DocumentPassageResponse> = {},
): DocumentPassageResponse {
  return {
    document_id: "d",
    chunk_id: "c",
    filename: "rules.pdf",
    file_type: "pdf",
    page_number: 2,
    page_count: 9,
    section: null,
    text: TEXT,
    highlight_start: 33,
    highlight_end: TEXT.length,
    pages: [page()],
    page_mark: "exact",
    ...over,
  };
}

function page(over: Record<string, unknown> = {}) {
  return {
    page_number: 2,
    image: "data:image/jpeg;base64,AA==",
    width: 600,
    height: 800,
    boxes: [
      [0.1, 0.2, 0.5, 0.25],
      [0.1, 0.25, 0.3, 0.3],
    ] as [number, number, number, number][],
    ...over,
  };
}

function show(data: DocumentPassageResponse | Error, snippet?: string) {
  if (data instanceof Error) passageOf.mockRejectedValue(data);
  else passageOf.mockResolvedValue(data);
  return renderWithProviders(
    <CitedPassage
      documentId="d"
      chunkId="c"
      start={33}
      end={TEXT.length}
      snippet={snippet}
    />,
  );
}

beforeEach(() => {
  passageOf.mockReset();
});

describe("CitedPassage", () => {
  it("marks the quote in the text and on its page", async () => {
    show(passage());
    const region = await screen.findByRole("region", {
      name: "Page 2 of rules.pdf",
    });
    expect(document.querySelector("mark")).toHaveTextContent(
      "Hotels cost 120 euros.",
    );
    expect(screen.getByText("Page 2 of 9")).toBeInTheDocument();
    // The page can be scrolled with the keyboard, and says what is marked.
    expect(region).toHaveAttribute("tabindex", "0");
    expect(region).toHaveAccessibleDescription(
      "The quote is marked on the page.",
    );
    const marks = region.querySelectorAll<HTMLElement>("[data-passage-mark]");
    expect(marks).toHaveLength(2);
    expect(parseFloat(marks[0].style.left)).toBeCloseTo(10);
    expect(parseFloat(marks[0].style.top)).toBeCloseTo(20);
    expect(parseFloat(marks[0].style.width)).toBeCloseTo(40);
    expect(parseFloat(marks[0].style.height)).toBeCloseTo(5);
    expect(passageOf).toHaveBeenCalledWith(
      "d",
      "c",
      expect.objectContaining({ start: 33, end: TEXT.length }),
    );
  });

  it.each([
    ["area", /inside the marked part/],
    ["none", /nothing is marked there/],
  ] as const)("says so when the page mark is %s", async (page_mark, note) => {
    show(passage({ page_mark, pages: [page({ boxes: [] })] }));
    expect(await screen.findByText(note)).toBeInTheDocument();
  });

  it("marks nothing when the exact place is not known", async () => {
    show(passage({ highlight_start: null, highlight_end: null, pages: [] }));
    expect(
      await screen.findByText(/exact sentence is not known/),
    ).toBeInTheDocument();
    expect(document.querySelector("mark")).toBeNull();
    expect(screen.getByText(/Trains are booked by the office/)).toBeVisible();
  });

  it("scrolls the page, not the panel, to the first mark", async () => {
    show(passage());
    const region = await screen.findByRole("region");
    // jsdom has no layout: every size is zero, so the frame stays at its start.
    expect([region.scrollTop, region.scrollLeft]).toEqual([0, 0]);
  });

  it("shows a loading state first", async () => {
    passageOf.mockReturnValue(new Promise(() => {}));
    renderWithProviders(<CitedPassage documentId="d" chunkId="c" />);
    await vi.waitFor(() => expect(passageOf).toHaveBeenCalled());
    expect(screen.getByRole("status")).toBeInTheDocument();
  });

  it("shows the stored quote at once, where it will stay", async () => {
    preloadCitedPassage();
    passageOf.mockReturnValue(new Promise(() => {}));
    const { rerender, container } = renderWithProviders(
      <CitedPassage
        documentId="d"
        chunkId="c"
        start={120}
        end={130}
        snippet="The stored quote."
        page={4}
      />,
    );
    expect(
      await screen.findByText("The stored quote.", { selector: "mark" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Page 4")).toBeInTheDocument();
    // Lines that hold the place of the text before and after the quote.
    expect(container.querySelectorAll("blockquote > span")).toHaveLength(5);

    rerender(
      <CitedPassage documentId="d" chunkId="c2" snippet="The stored quote." />,
    );
    // Without a known place nothing looks marked.
    expect(await screen.findByText("The stored quote.")).toBeInTheDocument();
    expect(document.querySelector("mark")).toBeNull();
  });

  it("shows the text when the page cannot be drawn", async () => {
    show(passage({ page_count: null, pages: [page({ image: null })] }));
    expect(
      await screen.findByText("The page cannot be shown right now."),
    ).toBeInTheDocument();
    expect(screen.getByText("Page 2")).toBeInTheDocument();
    expect(screen.queryByRole("region")).toBeNull();
    expect(document.querySelector("mark")).not.toBeNull();
  });

  it("shows the section of a file without pages, and no page note", async () => {
    show(passage({ page_number: null, section: "Travel > Hotels", pages: [] }));
    expect(await screen.findByText("Travel > Hotels")).toBeInTheDocument();
    expect(screen.queryByText(/page/i)).toBeNull();
  });

  it("cuts long context and counts characters like the server", async () => {
    // The emoji is one character for the server and two UTF-16 units here.
    const text = `\u{1F600}${"a".repeat(400)}QUOTE${"b".repeat(400)}`;
    show(
      passage({
        text,
        highlight_start: 401,
        highlight_end: 406,
        page_number: null,
        pages: [],
      }),
    );
    const mark = await screen.findByText("QUOTE", { selector: "mark" });
    expect(mark.parentElement!.textContent).toBe(
      `… ${"a".repeat(280)}QUOTE${"b".repeat(280)} …`,
    );
  });

  it("falls back to the stored quote when the source cannot be opened", async () => {
    show(new Error("gone"), "The stored quote.");
    expect(await screen.findByText("The stored quote.")).toBeInTheDocument();
    expect(await screen.findByText(/could not be opened/)).toBeInTheDocument();
  });

  it("explains a failure without a stored quote", async () => {
    show(new Error("gone"));
    expect(await screen.findByText(/could not be opened/)).toBeInTheDocument();
    expect(document.querySelector("blockquote")).toBeNull();
  });
});
