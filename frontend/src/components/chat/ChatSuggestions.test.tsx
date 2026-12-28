import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api/verified-answers", () => ({ listVerifiedAnswers: vi.fn() }));

import { ChatSuggestions } from "@/components/chat/ChatSuggestions";
import { listVerifiedAnswers } from "@/lib/api/verified-answers";

const list = vi.mocked(listVerifiedAnswers);

function renderSuggestions() {
  const onAsk = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ChatSuggestions organizationId="o1" onAsk={onAsk} />
    </QueryClientProvider>,
  );
  return onAsk;
}

const answers = (...questions: string[]) =>
  ({ items: questions.map((question) => ({ question })) }) as never;

describe("ChatSuggestions", () => {
  beforeEach(() => list.mockReset());

  it("offers up to four published questions, each once", async () => {
    list.mockResolvedValue(answers("A?", " A? ", " ", "B?", "C?", "D?", "E?"));
    const onAsk = renderSuggestions();

    fireEvent.click(await screen.findByRole("button", { name: "B?" }));

    expect(onAsk).toHaveBeenCalledWith("B?");
    expect(
      screen.getAllByRole("button").map((button) => button.textContent),
    ).toEqual(["A?", "B?", "C?", "D?"]);
    expect(list).toHaveBeenCalledWith({ status: "published", limit: 4 });
  });

  it("shows nothing without published answers or on an error", async () => {
    list.mockResolvedValueOnce(answers());
    renderSuggestions();
    list.mockRejectedValueOnce(new Error("no"));
    renderSuggestions();

    await waitFor(() => expect(list).toHaveBeenCalled());
    expect(screen.queryByRole("region")).toBeNull();
  });
});
