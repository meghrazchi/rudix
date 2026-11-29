import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChatWSClient } from "@/lib/chat-websocket";

class FakeWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static instances: FakeWebSocket[] = [];
  readyState = FakeWebSocket.CONNECTING;
  sent: string[] = [];
  closeCalls: Array<{ code?: number; reason?: string }> = [];
  onopen: (() => void) | null = null;
  onmessage: ((evt: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: ((evt: { code: number; reason: string }) => void) | null = null;

  constructor(readonly url: string) {
    FakeWebSocket.instances.push(this);
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(code?: number, reason?: string): void {
    this.closeCalls.push({ code, reason });
  }

  open(): void {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }
}

function makeClient() {
  const options = {
    url: "ws://api.test/chat/ws",
    getAuthParam: async () => ({ name: "ticket" as const, value: "t" }),
    onEvent: vi.fn(),
    onClose: vi.fn(),
    onStateChange: vi.fn(),
  };
  return { client: new ChatWSClient(options), options };
}

beforeEach(() => {
  FakeWebSocket.instances = [];
  vi.stubGlobal("WebSocket", FakeWebSocket);
});
afterEach(() => vi.unstubAllGlobals());

describe("ChatWSClient closed while connecting", () => {
  it("closes a socket that opens after the client was closed", async () => {
    const { client, options } = makeClient();
    await client.connect();
    const ws = FakeWebSocket.instances[0];
    client.close();
    expect(ws.closeCalls).toEqual([{ code: 1000, reason: "client_closed" }]);

    ws.open();
    expect(ws.closeCalls).toHaveLength(2);
    expect(options.onStateChange).not.toHaveBeenCalledWith("connected");
    expect(client.state).toBe("idle");
  });

  it("reports a close event after close() as a non-reconnecting close", async () => {
    const { client, options } = makeClient();
    await client.connect();
    const ws = FakeWebSocket.instances[0];
    client.close();
    ws.onclose?.({ code: 1000, reason: "client_closed" });
    expect(options.onClose).toHaveBeenCalledWith(1000, "client_closed", false);
  });

  it("does not open a socket when connect() runs after close()", async () => {
    const { client } = makeClient();
    client.close();
    await client.connect();
    expect(FakeWebSocket.instances).toHaveLength(0);
  });

  it("drops commands silently when there is no open socket", async () => {
    const { client } = makeClient();
    client.close();
    expect(() => client.send({ command: "chat.cancel" })).not.toThrow();
    expect(FakeWebSocket.instances).toHaveLength(0);
  });

  it("does not send on a socket that is still connecting", async () => {
    const { client } = makeClient();
    await client.connect();
    const ws = FakeWebSocket.instances[0];
    client.send({ command: "chat.cancel" });
    expect(ws.sent).toEqual([]);
    ws.open();
    expect(ws.sent.map((s) => JSON.parse(s).command)).toEqual(["chat.cancel"]);
  });
});
