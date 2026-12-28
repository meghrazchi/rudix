import { act, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { ChatThread } from "@/components/chat/ChatThread";
import { toTurnResponseFromHistoryMessage } from "@/components/chat/chat-turns";
import type { ChatTurn } from "@/components/chat/chat-types";
import type { ChatSessionMessageResponse } from "@/lib/api/chat";
import { createStreamingTextStore } from "@/lib/chat/streaming-text-store";

import { makeThreadProps, manualFrames } from "./chat-thread-fixtures";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_CHAT_WEBSOCKET_ENABLED = "true";
});

vi.mock("@/components/verified-answers/SuggestedKnowledgeCard", () => ({
  SuggestedKnowledgeCard: () => null,
}));

function wrap(children: ReactNode) {
  const client = new QueryClient();
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const citation = (id: string, filename: string) => ({
  document_id: `doc-${id}`,
  chunk_id: `chunk-${id}`,
  filename,
  page_number: 1,
  text_snippet: `Snippet ${id}`,
});

function citedTurn(): ChatTurn {
  return {
    question: "How much leave?",
    response: toTurnResponseFromHistoryMessage({
      message_id: "answer-rich",
      role: "assistant",
      content:
        "## Leave\n\nEmployees get **25 days** [1]. Carry-over is capped [2].\n\n`[1]` stays code.",
      confidence_score: 0.9,
      confidence_category: "high",
      citations: [
        citation("a", "Leave-Policy.pdf"),
        citation("b", "Handbook.docx"),
      ],
      created_at: "2026-05-14T10:00:00Z",
    } as ChatSessionMessageResponse),
  };
}

describe("rich answers in the chat thread (R05-12)", () => {
  it("renders Markdown with inline chips that open the citation preview", async () => {
    const props = makeThreadProps({ thread: [citedTurn()] });
    const { container } = render(wrap(<ChatThread {...props} />));

    const first = await screen.findByRole("button", {
      name: "Source 1: Leave-Policy.pdf",
    });
    expect(
      screen.getByRole("button", { name: "Source 2: Handbook.docx" }),
    ).toBeInTheDocument();
    expect(container.querySelector("h3")).toHaveTextContent("Leave");
    expect(container.querySelector("strong")).toHaveTextContent("25 days");
    expect(container.querySelector("code")).toHaveTextContent("[1]");

    fireEvent.click(first);
    expect(props.panel.setPreviewCitationSet).toHaveBeenCalled();
  });

  it("uses the sentence sources of the server, not the verified words", async () => {
    const turn = citedTurn();
    turn.response.answer = "Staff get 25 days. See [1] for more.";
    turn.response.sentence_sources = [
      { start: 0, end: 18, citation_numbers: [2] },
    ];
    render(wrap(<ChatThread {...makeThreadProps({ thread: [turn] })} />));
    expect(
      await screen.findByRole("button", { name: "Source 2: Handbook.docx" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Source 1: Leave-Policy.pdf" }),
    ).toBeNull();
    expect(screen.getByText(/See \[1\] for more/)).toBeInTheDocument();
  });

  it("says once, by its code, why an agent run stopped", async () => {
    const turn = citedTurn();
    turn.response.answer = "Run cancelled";
    turn.response.citations = [];
    turn.response.agent_run_error = {
      code: "cancelled",
      message: "Run cancelled",
    } as NonNullable<ChatTurn["response"]["agent_run_error"]>;
    render(wrap(<ChatThread {...makeThreadProps({ thread: [turn] })} />));
    expect(
      await screen.findByText("It stopped because: the run was cancelled."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Run cancelled")).toBeNull();
  });

  it("streams Markdown into blocks and keeps closed blocks in place", async () => {
    const frames = manualFrames();
    const store = createStreamingTextStore(frames.scheduler);
    render(
      wrap(
        <ChatThread {...makeThreadProps({ pendingQuestion: "q", store })} />,
      ),
    );
    await act(async () => {
      await import("@/components/chat/rich-answer/RichAnswer");
    });

    act(() => {
      store.append("**First** block.\n\nSecond");
      frames.frame();
    });
    const answer = await screen.findByTestId("streaming-answer");
    await screen.findByText("First");
    const closed = answer.querySelector('[data-answer-block="closed"] p');
    expect(closed).toHaveTextContent("First block.");

    act(() => {
      store.append(" block.\n\n```\ncode");
      frames.frame();
    });
    expect(answer.querySelector('[data-answer-block="closed"] p')).toBe(closed);
    expect(answer.querySelector("pre")).toHaveTextContent("code");
    expect(answer).toHaveAttribute("data-stream-state", "provisional");

    // The final text brings its numbers along, before the turn is stored.
    expect(answer.querySelector("button")).toBeNull();
    act(() => {
      store.replace("**First** block.\n\nSecond block.", {
        final: true,
        sources: [{ start: 0, end: 16, citation_numbers: [1] }],
        citations: [citation("a", "Leave-Policy.pdf")],
      });
      frames.frame();
    });
    expect(answer).toHaveTextContent("First block.");
    expect(answer.querySelector("p")!.textContent).toBe("First block.\u00A01");
  });
});
