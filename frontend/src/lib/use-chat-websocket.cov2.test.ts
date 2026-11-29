import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const resolveChatWsAuthParam = vi.fn();

vi.mock("@/lib/chat-ws-auth", () => ({
  resolveChatWsAuthParam: () => resolveChatWsAuthParam(),
}));

import type { ChatWSEvent } from "@/lib/chat-websocket";
import { useChatWebSocket } from "@/lib/use-chat-websocket";

class FakeWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static instances: FakeWebSocket[] = [];
  readonly url: string;
  readyState = FakeWebSocket.CONNECTING;
  sent: string[] = [];
  closeCalls = 0;
  onopen: (() => void) | null = null;
  onmessage: ((evt: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: ((evt: { code: number; reason: string }) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(code = 1000, reason = ""): void {
    this.closeCalls += 1;
    this.readyState = 3;
    this.onclose?.({ code, reason });
  }

  open(): void {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }

  drop(code = 1006): void {
    this.readyState = 3;
    this.onclose?.({ code, reason: "" });
  }
}

function last(): FakeWebSocket {
  return FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
}

function emit(ws: FakeWebSocket, event: Partial<ChatWSEvent>) {
  act(() => {
    ws.onmessage?.({
      data: JSON.stringify({ message_id: "m-1", payload: null, ...event }),
    });
  });
}

const query = { question: "q", rerank: true } as never;

async function startedRun() {
  const hook = renderHook(() => useChatWebSocket());
  act(() => hook.result.current.sendQuery(query));
  await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1));
  act(() => last().open());
  return hook;
}

beforeEach(() => {
  FakeWebSocket.instances = [];
  resolveChatWsAuthParam.mockReset();
  let n = 0;
  resolveChatWsAuthParam.mockImplementation(async () => ({
    name: "ticket",
    value: `tkt-${++n}`,
  }));
  vi.stubGlobal("WebSocket", FakeWebSocket);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("useChatWebSocket event handling", () => {
  it("walks through the pipeline phases", async () => {
    const { result } = await startedRun();
    const seq = (n: number) => ({ stream_sequence: n });
    const phases: string[] = [];
    const step = (event: ChatWSEvent["event"], n: number) => {
      emit(last(), { event, ...seq(n) });
      phases.push(result.current.phase);
    };
    step("connection.ready", 1);
    step("chat.request.received", 2);
    step("chat.scope.validated", 3);
    step("retrieval.started", 4);
    step("retrieval.completed", 5);
    step("rerank.started", 6);
    step("rerank.completed", 7);
    step("generation.started", 8);
    step("citation.validation.started", 9);
    step("citation.validation.completed", 10);
    step("some.unknown.event" as never, 11);
    expect(phases).toEqual([
      "connecting",
      "connecting",
      "scope_validated",
      "retrieving",
      "retrieving",
      "reranking",
      "reranking",
      "generating",
      "validating_citations",
      "validating_citations",
      "validating_citations",
    ]);
    expect(result.current.isPending).toBe(true);
  });

  it("ignores non-string delta and replace text", async () => {
    const { result } = await startedRun();
    emit(last(), { event: "generation.delta", payload: { text: 5 } });
    emit(last(), { event: "generation.delta", payload: null });
    emit(last(), { event: "generation.replace", payload: { text: null } });
    expect(result.current.partialAnswer).toBe("");
    emit(last(), { event: "generation.delta", payload: { text: "ok" } });
    expect(result.current.partialAnswer).toBe("ok");
  });

  it("builds a sorted, updatable activity timeline", async () => {
    const { result } = await startedRun();
    const stepEvent = (payload: Record<string, unknown> | null) =>
      emit(last(), { event: "activity.step.update", payload });
    stepEvent({
      step_key: "b",
      sequence: 2,
      label: "Second",
      state: "running",
    });
    stepEvent({
      step_key: "a",
      sequence: 1,
      label: "First",
      state: "completed",
      detail: "d",
      duration_ms: 12,
    });
    stepEvent(null);
    expect(result.current.timelineSteps).toEqual([
      {
        stepKey: "a",
        sequence: 1,
        label: "First",
        state: "completed",
        detail: "d",
        durationMs: 12,
      },
      {
        stepKey: "b",
        sequence: 2,
        label: "Second",
        state: "running",
        detail: null,
        durationMs: null,
      },
    ]);
    stepEvent({
      step_key: "b",
      sequence: 2,
      label: "Second",
      state: "completed",
      duration_ms: 7,
    });
    expect(result.current.timelineSteps[1]).toMatchObject({
      state: "completed",
      durationMs: 7,
    });
    expect(result.current.timelineSteps).toHaveLength(2);
  });

  it("completes without a response payload and ignores a duplicate terminal frame", async () => {
    const { result } = await startedRun();
    emit(last(), { event: "chat.completed", payload: {} });
    expect(result.current.phase).toBe("completed");
    expect(result.current.finalResponse).toBeNull();
    emit(last(), { event: "chat.error", safe_error_code: "late" });
    expect(result.current.phase).toBe("completed");
    expect(result.current.error).toBeNull();
  });

  it("completes a frame without a message id", async () => {
    const { result } = await startedRun();
    emit(last(), {
      event: "chat.completed",
      message_id: undefined,
      payload: { response: { answer: "A" } },
    });
    expect(result.current.finalResponse).toEqual({ answer: "A" });
  });

  it("clears reconnecting on chat.resumed", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { result } = await startedRun();
    emit(last(), { event: "generation.started", stream_sequence: 1 });
    act(() => last().drop());
    await waitFor(() => expect(result.current.reconnecting).toBe(true));
    emit(last(), { event: "chat.resumed", stream_sequence: 2 });
    expect(result.current.reconnecting).toBe(false);
  });

  it("surfaces server errors, defaulting the code", async () => {
    const withCode = await startedRun();
    emit(last(), { event: "chat.error", safe_error_code: "rate_limited" });
    expect(withCode.result.current.error).toBe("rate_limited");
    expect(withCode.result.current.phase).toBe("error");
    withCode.unmount();

    FakeWebSocket.instances = [];
    const noCode = await startedRun();
    emit(last(), { event: "chat.error" });
    expect(noCode.result.current.error).toBe("unknown_error");
  });

  it("moves to cancelled", async () => {
    const { result } = await startedRun();
    emit(last(), { event: "chat.cancelled" });
    expect(result.current.phase).toBe("cancelled");
    expect(result.current.isPending).toBe(false);
  });
});

describe("useChatWebSocket commands and lifecycle", () => {
  it("ignores a second query while a run is pending and strips _scopeLabel", async () => {
    const { result } = await startedRun();
    expect(JSON.parse(last().sent[0])).toMatchObject({
      command: "chat.start",
      payload: { question: "q", rerank: true },
    });
    act(() =>
      result.current.sendQuery({
        question: "again",
        _scopeLabel: "All",
      } as never),
    );
    expect(last().sent).toHaveLength(1);

    emit(last(), { event: "chat.completed", payload: {} });
    act(() =>
      result.current.sendQuery({
        question: "next",
        _scopeLabel: "All",
      } as never),
    );
    const sent = last().sent.map((s) => JSON.parse(s));
    const second = sent[sent.length - 1];
    expect(second.payload).toEqual({ question: "next" });
    expect(typeof second.request_id).toBe("string");
  });

  it("falls back to a timestamp request id without crypto.randomUUID", async () => {
    vi.stubGlobal("crypto", {});
    const hook = renderHook(() => useChatWebSocket());
    act(() => hook.result.current.sendQuery(query));
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1));
    act(() => last().open());
    expect(JSON.parse(last().sent[0]).request_id).toMatch(/^\d+$/);
  });

  it("reconnects an existing disconnected client for the next query", async () => {
    const { result } = await startedRun();
    emit(last(), { event: "chat.completed", payload: {} });
    act(() => last().drop(1000));
    await waitFor(() => expect(result.current.phase).toBe("completed"));
    act(() => result.current.sendQuery(query));
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(2));
    act(() => last().open());
    expect(JSON.parse(last().sent[0]).command).toBe("chat.start");
  });

  it("sends chat.cancel and is a no-op without a client", async () => {
    const idle = renderHook(() => useChatWebSocket());
    expect(() => act(() => idle.result.current.cancel())).not.toThrow();
    idle.unmount();

    const { result } = await startedRun();
    act(() => result.current.cancel());
    expect(JSON.parse(last().sent[last().sent.length - 1])).toEqual({
      command: "chat.cancel",
    });
  });

  it("resets all state and closes the socket", async () => {
    const { result } = await startedRun();
    const ws = last();
    emit(ws, { event: "generation.delta", payload: { text: "partial" } });
    emit(ws, { event: "chat.error", safe_error_code: "x" });
    act(() => result.current.reset());
    expect(ws.closeCalls).toBeGreaterThan(0);
    expect(result.current.phase).toBe("idle");
    expect(result.current.error).toBeNull();
    expect(result.current.finalResponse).toBeNull();
    expect(result.current.timelineSteps).toEqual([]);
    expect(result.current.partialAnswer).toBe("");
  });

  it("closes the socket on unmount", async () => {
    const { unmount } = await startedRun();
    const ws = last();
    unmount();
    expect(ws.closeCalls).toBeGreaterThan(0);
  });
});

describe("useChatWebSocket connection failures", () => {
  it("reports a missing ticket as ws_ticket_unavailable", async () => {
    resolveChatWsAuthParam.mockRejectedValue(new Error("no ticket"));
    const { result } = renderHook(() => useChatWebSocket());
    act(() => result.current.sendQuery(query));
    await waitFor(() => expect(result.current.phase).toBe("error"));
    expect(result.current.error).toBe("ws_ticket_unavailable");
    expect(FakeWebSocket.instances).toHaveLength(0);
  });

  it("reports a socket error before any run as connection_failed", async () => {
    const { result } = renderHook(() => useChatWebSocket());
    act(() => result.current.sendQuery(query));
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1));
    act(() => {
      last().onerror?.();
      last().drop(1008);
    });
    expect(result.current.error).toBe("connection_failed");
    expect(result.current.phase).toBe("error");
  });

  it("reports a clean non-retryable close as connection_lost", async () => {
    const { result } = await startedRun();
    act(() => last().drop(1008));
    expect(result.current.error).toBe("connection_lost");
    expect(result.current.phase).toBe("error");
  });

  it("fails with resume_unavailable when the drop came before the server named the message", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { result } = await startedRun();
    act(() => last().drop());
    await waitFor(() => expect(result.current.reconnecting).toBe(true));
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(2));
    act(() => last().open());
    expect(result.current.reconnecting).toBe(false);
    expect(result.current.error).toBe("resume_unavailable");
    expect(result.current.phase).toBe("error");
  });

  it("fails with connection_lost when the reconnect attempt is refused for good", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { result } = await startedRun();
    emit(last(), { event: "generation.started", stream_sequence: 1 });
    act(() => last().drop());
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(2));
    act(() => last().drop(4401));
    await waitFor(() => expect(result.current.phase).toBe("error"));
    expect(result.current.error).toBe("connection_lost");
    expect(result.current.reconnecting).toBe(false);
  });

  it("does not overwrite a terminal phase when the connection later closes", async () => {
    const { result } = await startedRun();
    emit(last(), { event: "chat.completed", payload: {} });
    act(() => last().drop(1008));
    expect(result.current.phase).toBe("completed");
    expect(result.current.error).toBeNull();
  });
});
