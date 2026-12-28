import { act, fireEvent, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useCitationLinks } from "@/components/chat/hooks/useCitationLinks";
import type { ChatCitationResponse } from "@/lib/api/chat";
import { getDocumentPassage } from "@/lib/api/documents";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/documents", () => ({
  getDocumentPassage: vi.fn(async () => ({})),
}));
vi.mock("@/components/citations/CitedPassage", () => ({
  preloadCitedPassage: vi.fn(),
}));

const CITATIONS = [
  { document_id: "d1", chunk_id: "c1", start_offset: 1, end_offset: 5 },
  { document_id: "d2", chunk_id: "" },
] as ChatCitationResponse[];

function Answer({
  open = null,
  citations = CITATIONS,
}: {
  open?: number | null;
  citations?: ChatCitationResponse[];
}) {
  const ref = useRef<HTMLElement>(null);
  const props = useCitationLinks(ref, citations, open);
  return (
    <article ref={ref} {...props}>
      <p>text</p>
      <button data-citation-number="1">number 1</button>
      <button data-citation-number="1">row 1</button>
      <button data-citation-number="2">row 2</button>
    </article>
  );
}

const marked = (attribute: string) =>
  [...document.querySelectorAll(`[${attribute}]`)].map((e) => e.textContent);

beforeEach(() => {
  vi.useFakeTimers();
  vi.mocked(getDocumentPassage).mockClear();
});
afterEach(() => vi.useRealTimers());

describe("useCitationLinks", () => {
  it("marks a number and its source together, by pointer and by focus", () => {
    renderWithProviders(<Answer />);
    fireEvent.pointerOver(screen.getByText("row 1"));
    expect(marked("data-linked")).toEqual(["number 1", "row 1"]);
    fireEvent.pointerOver(screen.getByText("text"));
    expect(marked("data-linked")).toEqual([]);
    fireEvent.focus(screen.getByText("row 2"));
    expect(marked("data-linked")).toEqual(["row 2"]);
    fireEvent.blur(screen.getByText("row 2"));
    expect(marked("data-linked")).toEqual([]);
  });

  it("keeps the opened source marked", () => {
    const { rerender } = renderWithProviders(<Answer open={1} />);
    expect(marked("data-open")).toEqual(["number 1", "row 1"]);
    rerender(<Answer citations={[]} />);
    expect(marked("data-open")).toEqual([]);
  });

  it("loads a passage only when the reader rests on its source", () => {
    renderWithProviders(<Answer />);
    fireEvent.pointerOver(screen.getByText("row 1"));
    act(() => vi.advanceTimersByTime(60));
    fireEvent.pointerOver(screen.getByText("row 2"));
    act(() => vi.advanceTimersByTime(500));
    expect(getDocumentPassage).not.toHaveBeenCalled();
    fireEvent.pointerOver(screen.getByText("number 1"));
    act(() => vi.advanceTimersByTime(120));
    expect(getDocumentPassage).toHaveBeenCalledWith(
      "d1",
      "c1",
      expect.objectContaining({ start: 1, end: 5 }),
    );
  });
});
