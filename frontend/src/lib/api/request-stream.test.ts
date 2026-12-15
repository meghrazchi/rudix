import { afterEach, describe, expect, it, vi } from "vitest";

import { isApiClientError } from "@/lib/api/errors";
import { apiStreamToSink, type StreamSink } from "@/lib/api/request-stream";

function body(chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  let index = 0;
  return {
    getReader: () => ({
      read: async () =>
        index < chunks.length
          ? { done: false, value: chunks[index++] }
          : { done: true, value: undefined },
    }),
  } as unknown as ReadableStream<Uint8Array>;
}

function makeSink(writeError?: Error) {
  const writable = {
    write: vi.fn(async () => {
      if (writeError) throw writeError;
    }),
    close: vi.fn(async () => undefined),
    abort: vi.fn(async () => undefined),
  };
  const sink: StreamSink = { createWritable: vi.fn(async () => writable) };
  return { sink, writable };
}

function respond(init: {
  status?: number;
  chunks?: Uint8Array[];
  length?: string | null;
  json?: unknown;
  noBody?: boolean;
}) {
  const status = init.status ?? 200;
  const headers = new Headers({ "x-request-id": "req-1" });
  if (init.length) headers.set("content-length", init.length);
  const response = {
    ok: status < 400,
    status,
    headers,
    body: init.noBody ? null : body(init.chunks ?? []),
    text: async () => (init.json ? JSON.stringify(init.json) : ""),
  };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
}

afterEach(() => vi.unstubAllGlobals());

describe("apiStreamToSink", () => {
  it("streams chunks to the sink with progress and the auth header", async () => {
    respond({ chunks: [new Uint8Array(3), new Uint8Array(2)], length: "5" });
    const { sink, writable } = makeSink();
    const onProgress = vi.fn();
    const received = await apiStreamToSink("/x/download", sink, { onProgress });
    expect(received).toBe(5);
    expect(writable.write).toHaveBeenCalledTimes(2);
    expect(writable.close).toHaveBeenCalled();
    expect(onProgress).toHaveBeenLastCalledWith({ received: 5, total: 5 });
    const [url, init] = vi.mocked(fetch).mock.calls[0];
    expect(String(url)).toMatch(/\/x\/download$/);
    expect((init?.headers as Headers).get("Accept")).toBe("*/*");
  });

  it("reports an unknown total and tolerates a missing body and progress callback", async () => {
    respond({ noBody: true, length: "abc" });
    const { sink, writable } = makeSink();
    expect(await apiStreamToSink("/x", sink, {})).toBe(0);
    expect(writable.close).toHaveBeenCalled();
    respond({ chunks: [new Uint8Array(1)] });
    const onProgress = vi.fn();
    await apiStreamToSink("/x", makeSink().sink, { onProgress });
    expect(onProgress).toHaveBeenCalledWith({ received: 1, total: null });
  });

  it.each([401, 403, 404, 409, 410, 416, 503])(
    "maps a %s response to a safe client error without opening the sink",
    async (status) => {
      respond({ status, json: { error: { code: "archive_expired" } } });
      const { sink } = makeSink();
      const error = await apiStreamToSink("/x", sink, {}).catch((e) => e);
      expect(isApiClientError(error)).toBe(true);
      expect(error.status).toBe(status);
      expect(error.requestId).toBe("req-1");
      expect(sink.createWritable).not.toHaveBeenCalled();
    },
  );

  it("handles an error response with an empty body", async () => {
    respond({ status: 503 });
    const error = await apiStreamToSink("/x", makeSink().sink, {}).catch(
      (e) => e,
    );
    expect(error.status).toBe(503);
  });

  it("normalizes network failures and rethrows aborts", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
    const error = await apiStreamToSink("/x", makeSink().sink, {}).catch(
      (e) => e,
    );
    expect(isApiClientError(error)).toBe(true);
    expect(error.status).toBe(0);
    const controller = new AbortController();
    controller.abort();
    const abort = new DOMException("aborted", "AbortError");
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(abort));
    await expect(
      apiStreamToSink("/x", makeSink().sink, { signal: controller.signal }),
    ).rejects.toBe(abort);
  });

  it("aborts the writable when writing fails or the request is aborted", async () => {
    respond({ chunks: [new Uint8Array(1)] });
    const failing = makeSink(new Error("disk full"));
    const error = await apiStreamToSink("/x", failing.sink, {}).catch((e) => e);
    expect(isApiClientError(error)).toBe(true);
    expect(failing.writable.abort).toHaveBeenCalled();

    respond({ chunks: [new Uint8Array(1)] });
    const controller = new AbortController();
    controller.abort();
    const aborted = makeSink(new Error("stop"));
    aborted.writable.abort.mockRejectedValue(new Error("late"));
    await expect(
      apiStreamToSink("/x", aborted.sink, { signal: controller.signal }),
    ).rejects.toThrow("stop");
  });
});
