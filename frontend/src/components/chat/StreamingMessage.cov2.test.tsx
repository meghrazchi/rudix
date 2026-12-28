import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_CHAT_WEBSOCKET_ENABLED = "true";
});

import { StreamingMessage } from "@/components/chat/StreamingMessage";
import { createStreamingTextStore } from "@/lib/chat/streaming-text-store";

const syncScheduler = {
  schedule: (callback: () => void) => callback(),
  cancel: () => undefined,
};

type Stream = Parameters<typeof StreamingMessage>[0]["stream"];

function renderMessage(stream: Partial<Stream> = {}) {
  render(
    <ul>
      <StreamingMessage
        pendingQuestion="What changed?"
        stream={{
          textStore: createStreamingTextStore(),
          phaseLabel: null,
          isFinishing: false,
          ...stream,
        }}
      />
    </ul>,
  );
}

afterEach(() => vi.useRealTimers());

describe("StreamingMessage", () => {
  it("says what happens in one line before the first words", () => {
    renderMessage({ phaseLabel: "Searching your files..." });
    expect(screen.getByText("What changed?")).toBeInTheDocument();
    expect(screen.getAllByRole("status")[0]).toHaveTextContent(
      "Searching your files...",
    );
  });

  it("tells after a while that it still works, and can be stopped", () => {
    vi.useFakeTimers();
    renderMessage();
    expect(
      screen.getByText("Looking for the answer in your files..."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/longer than usual/)).toBeNull();
    act(() => vi.advanceTimersByTime(15_000));
    expect(screen.getByText(/longer than usual/)).toBeInTheDocument();
  });

  it("shows below the text what is still left to do", () => {
    const textStore = createStreamingTextStore(syncScheduler);
    act(() => textStore.replace("The answer.", { final: true }));
    renderMessage({
      textStore,
      phaseLabel: "Checking the sources...",
      isFinishing: true,
    });
    expect(screen.getByTestId("streaming-answer")).toHaveTextContent(
      "The answer.",
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "Checking the sources...",
    );
  });

  it("shows no status line while words arrive", () => {
    const textStore = createStreamingTextStore(syncScheduler);
    act(() => textStore.replace("The answer.", { final: true }));
    renderMessage({ textStore, phaseLabel: "Writing the answer..." });
    expect(screen.queryByRole("status")).toBeNull();
  });
});
