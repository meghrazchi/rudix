import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import RichAnswer from "@/components/chat/rich-answer/RichAnswer";
import { withSourceTokens } from "@/components/chat/rich-answer/source-tokens";
import type { SentenceSourceResponse } from "@/lib/api/chat";

/** The range of `sentence` in `text`, as the server counts it (UTF-16 units). */
function source(
  text: string,
  sentence: string,
  ...numbers: number[]
): SentenceSourceResponse {
  const start = text.indexOf(sentence);
  expect(start).toBeGreaterThanOrEqual(0);
  return { start, end: start + sentence.length, citation_numbers: numbers };
}

function show(
  text: string,
  sources: SentenceSourceResponse[] | null,
  citationCount = 3,
) {
  const { container } = render(
    <RichAnswer
      text={text}
      className="answer"
      citationCount={citationCount}
      sources={sources}
      renderCitation={(index) => (
        <button type="button">{`#${index + 1}`}</button>
      )}
    />,
  );
  return container;
}

/** Visible text with the chips as "#n" and plain spaces. */
function shown(container: HTMLElement): string {
  return container.textContent!.replaceAll("\u00A0", " ").trim();
}

describe("numbers from the sentence sources", () => {
  it("stand behind their sentence, several in one place", () => {
    const text = "Staff get 30 days. This is a note. They end in March.";
    const container = show(text, [
      source(text, "Staff get 30 days.", 1),
      source(text, "They end in March.", 1, 3),
    ]);
    expect(shown(container)).toBe(
      "Staff get 30 days. #1 This is a note. They end in March. #1#3",
    );
  });

  it("follow items and table rows without breaking them", () => {
    const text =
      "# Leave\n\n- **Paid** days: 30.\n- Carry over: 5.\n\n| Case | Days |\n| --- | --- |\n| Sick | 10 |\n| Move | 1 |";
    const container = show(text, [
      source(text, "**Paid** days: 30.", 1),
      source(text, "Carry over: 5.", 2),
      source(text, "Sick | 10", 3),
    ]);
    const items = [...container.querySelectorAll("li")].map(shown);
    expect(items).toEqual(["Paid days: 30. #1", "Carry over: 5. #2"]);
    expect(container.querySelector("li strong")).toHaveTextContent("Paid");
    // Tables are shown as written, so the number stays in its row.
    expect(shown(container)).toContain("| Sick | 10 #3 |\n| Move | 1 |");
    expect(container.querySelector("h3")).toHaveTextContent("Leave");
  });

  it("stand below a code block and leave the code as it is", () => {
    const block = '```sh\ndeploy --only "a[1]"\n```';
    const text = `Run this:\n\n${block}\n\nDone.`;
    const container = show(text, [source(text, block, 2)]);
    expect(container.querySelector("pre")!.textContent).toContain('"a[1]"');
    expect(container.querySelector("pre button")).toBeNull();
    expect(screen.getByRole("button")).toHaveTextContent("#2");
    expect(shown(container)).toMatch(/Done\.$/);
  });

  it("count like the server when there are emoji, Persian or Arabic", () => {
    const text =
      "🚀👩‍💻 First point. مرخصی سالانه ۳۰ روز است. مدة الإجازة ثلاثون يومًا؟";
    const container = show(text, [
      source(text, "🚀👩‍💻 First point.", 1),
      source(text, "مرخصی سالانه ۳۰ روز است.", 2),
      source(text, "مدة الإجازة ثلاثون يومًا؟", 3),
    ]);
    expect(shown(container)).toBe(
      "🚀👩‍💻 First point. #1 مرخصی سالانه ۳۰ روز است. #2 مدة الإجازة ثلاثون يومًا؟ #3",
    );
  });

  it("are the only numbers: brackets in the answer stay text", () => {
    const text = "See clause [2] first.";
    expect(shown(show(text, []))).toBe(text);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("come from the brackets for an answer from before", () => {
    expect(shown(show("Thirty days [2].", null))).toBe("Thirty days #2.");
  });
});

describe("withSourceTokens", () => {
  const range = (start: number, end: number, ...numbers: number[]) => ({
    start,
    end,
    citation_numbers: numbers,
  });

  it("drops numbers without a citation and ranges that do not fit", () => {
    expect(
      withSourceTokens(
        "One. Two.",
        [range(0, 4, 0, 4), range(5, 99, 1), range(5, 9, 9, 2)],
        2,
      ),
    ).toBe("One. Two.\u00A0\uE0002\uE001");
  });

  it("does not take a token that is written in the answer", () => {
    const text = "Bad \uE0001\uE001 text.";
    expect(withSourceTokens(text, [], 1)).toBe("Bad \uFFFD1\uFFFD text.");
    expect(shown(show(text, [], 1))).not.toContain("#");
  });
});
