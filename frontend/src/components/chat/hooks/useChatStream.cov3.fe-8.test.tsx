import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { useChatStream } from "@/components/chat/hooks/useChatStream";
import type { UseChatWebSocketResult } from "@/lib/use-chat-websocket";

vi.hoisted(() => {
  // CHAT_WEBSOCKET_ENABLED is a module-level constant frozen at import time.
  process.env.NEXT_PUBLIC_CHAT_WEBSOCKET_ENABLED = "true";
});

const ws = vi.hoisted(() => ({
  state: {
    phase: "idle",
    partialAnswer: "",
    finalResponse: null as unknown,
    reconnecting: false,
  },
  sendQuery: vi.fn(),
}));

vi.mock("@/lib/use-chat-websocket", () => ({
  useChatWebSocket: () =>
    ({
      ...ws.state,
      error: null,
      isPending: true,
      sendQuery: ws.sendQuery,
      cancel: vi.fn(),
      reset: vi.fn(),
    }) as unknown as UseChatWebSocketResult,
}));

vi.mock("@/lib/api/chat", () => ({ queryChat: vi.fn() }));

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient();
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("useChatStream (WebSocket) defaults", () => {
  it("shows reconnecting, exposes live text and defaults the context", async () => {
    const onCompleted = vi.fn();
    const view = renderHook(
      () =>
        useChatStream({ onCompleted, onFailed: vi.fn(), onAborted: vi.fn() }),
      { wrapper },
    );

    ws.state = { ...ws.state, phase: "generating", reconnecting: true };
    view.rerender();
    expect(view.result.current.phaseLabel).toBe(
      "The connection was lost. Connecting again...",
    );
    expect(view.result.current.isFinishing).toBe(true);

    ws.state = { ...ws.state, reconnecting: false, partialAnswer: "Half" };
    view.rerender();
    expect(view.result.current.partialAnswer).toBe("Half");

    act(() => view.result.current.send({ question: "Q", rerank: true }));
    expect(ws.sendQuery).toHaveBeenCalledWith({ question: "Q", rerank: true });

    ws.state = {
      ...ws.state,
      phase: "completed",
      finalResponse: { message_id: "m-1" },
    };
    await act(async () => {
      view.rerender();
    });
    expect(onCompleted).toHaveBeenCalledWith(
      { message_id: "m-1" },
      { question: "Q", sessionId: null, scopeLabel: null },
    );
  });
});
