import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import {
  AnswerText,
  PlainAnswerText,
  preloadRichAnswer,
} from "@/components/chat/rich-answer/AnswerText";
import {
  CHAT_RICH_ANSWERS_DEFAULT,
  isChatRichAnswersEnabled,
} from "@/lib/runtime-config";

const original = process.env.NEXT_PUBLIC_CHAT_RICH_ANSWERS;

afterEach(() => {
  if (original === undefined) delete process.env.NEXT_PUBLIC_CHAT_RICH_ANSWERS;
  else process.env.NEXT_PUBLIC_CHAT_RICH_ANSWERS = original;
});

describe("NEXT_PUBLIC_CHAT_RICH_ANSWERS", () => {
  it("uses the recorded default when unset or unparsable", () => {
    delete process.env.NEXT_PUBLIC_CHAT_RICH_ANSWERS;
    expect(isChatRichAnswersEnabled()).toBe(CHAT_RICH_ANSWERS_DEFAULT);
    process.env.NEXT_PUBLIC_CHAT_RICH_ANSWERS = "maybe";
    expect(isChatRichAnswersEnabled()).toBe(CHAT_RICH_ANSWERS_DEFAULT);
  });

  it.each([
    ["false", false],
    ["off", false],
    ["true", true],
    ["1", true],
  ])("%s -> %s", (value, expected) => {
    process.env.NEXT_PUBLIC_CHAT_RICH_ANSWERS = value;
    expect(isChatRichAnswersEnabled()).toBe(expected);
  });
});

describe("AnswerText", () => {
  it("renders plain text with the original typography when the flag is off", () => {
    process.env.NEXT_PUBLIC_CHAT_RICH_ANSWERS = "false";
    preloadRichAnswer();
    const { container } = render(
      <AnswerText
        text={"**not bold** [1]"}
        className="text-[16px] leading-relaxed"
        citationCount={1}
        renderCitation={() => <button type="button">chip</button>}
      />,
    );
    const paragraph = container.querySelector("p");
    expect(paragraph?.className).toBe(
      "text-[16px] leading-relaxed whitespace-pre-wrap",
    );
    expect(paragraph?.textContent).toBe("**not bold** [1]");
    expect(container.querySelector("strong, button")).toBeNull();
  });

  it("shows the plain renderer first, then the lazily loaded rich one", async () => {
    process.env.NEXT_PUBLIC_CHAT_RICH_ANSWERS = "true";
    preloadRichAnswer();
    const { container } = render(
      <AnswerText
        text={"**Bold** answer [1]"}
        className="text-sm"
        citationCount={1}
        containerProps={{ "data-testid": "answer" }}
        renderCitation={() => <button type="button">chip</button>}
      />,
    );
    expect(await screen.findByRole("button", { name: "chip" })).toBeVisible();
    expect(container.querySelector("strong")).toHaveTextContent("Bold");
    expect(screen.getByTestId("answer")).toHaveAttribute(
      "data-rich-answer",
      "true",
    );
  });

  it("plain renderer keeps the trailing node inline", () => {
    render(
      <PlainAnswerText
        text="partial"
        className=""
        containerProps={{ "data-testid": "plain" }}
        trailing={<span data-testid="caret" />}
      />,
    );
    expect(screen.getByTestId("plain")).toContainElement(
      screen.getByTestId("caret"),
    );
  });
});
