import { normalizeApiError, normalizeNetworkError } from "@/lib/api/errors";
import {
  buildHeaders,
  parseJsonOrText,
  resolveResponseRequestId,
  toAbsoluteUrl,
  type ApiRequestOptions,
} from "@/lib/api/request";

// Streaming download helper (1.7.0). It uses the same base URL, bearer token and
// error mapping as `apiRequest`, but hands the body to a writable sink chunk by
// chunk, so a large archive is never held in memory.

export type StreamProgress = { received: number; total: number | null };

/** The part of a File System Access writable handle this helper needs. */
export type StreamSink = {
  createWritable: () => Promise<{
    write: (chunk: Uint8Array) => Promise<void>;
    close: () => Promise<void>;
    abort: (reason?: unknown) => Promise<void>;
  }>;
};

export async function apiStreamToSink(
  path: string,
  sink: StreamSink,
  options: {
    signal?: AbortSignal;
    onProgress?: (progress: StreamProgress) => void;
  } & Pick<ApiRequestOptions, "apiBaseUrl">,
): Promise<number> {
  const headers = buildHeaders({ headers: { Accept: "*/*" } }, "GET");
  let response: Response;
  try {
    response = await fetch(toAbsoluteUrl(path, options.apiBaseUrl), {
      method: "GET",
      headers,
      signal: options.signal,
    });
  } catch (error) {
    if (options.signal?.aborted) throw error;
    throw normalizeNetworkError(error);
  }
  if (!response.ok) {
    throw normalizeApiError({
      status: response.status,
      payload: await parseJsonOrText(response),
      requestId: resolveResponseRequestId(response),
    });
  }

  const declared = Number(response.headers.get("content-length"));
  const total = Number.isFinite(declared) && declared > 0 ? declared : null;
  const writable = await sink.createWritable();
  let received = 0;
  try {
    const reader = response.body?.getReader();
    if (reader) {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        await writable.write(value);
        received += value.byteLength;
        options.onProgress?.({ received, total });
      }
    }
    await writable.close();
  } catch (error) {
    await writable.abort(error).catch(() => undefined);
    if (options.signal?.aborted) throw error;
    throw normalizeNetworkError(error);
  }
  return received;
}
