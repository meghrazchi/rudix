import { vi } from "vitest";

import { ApiClientError } from "@/lib/api/errors";

export type FakeCall = {
  path: string;
  method: string;
  query: Record<string, string>;
  json?: unknown;
};

type Reply = unknown | ((call: FakeCall) => unknown);

/** A failed answer with the given HTTP status. */
export function apiFailure(status: number, message = "Failed"): ApiClientError {
  return new ApiClientError({
    status,
    code: status === 403 ? "forbidden" : "failed",
    message,
    details: null,
    requestId: `req-${status}`,
    userMessage: message,
    actionMessage: null,
    retryable: false,
  });
}

/**
 * Answers `apiRequest` by "METHOD /path" (GET may be left out) and records the
 * calls. An Error as the reply is thrown; an unknown path answers 404.
 *
 * vi.mock("@/lib/api/request", async (original) => ({
 *   ...(await original<object>()), apiRequest: api.request }));
 */
export function createFakeApi() {
  const calls: FakeCall[] = [];
  const replies = new Map<string, Reply>();
  const request = vi.fn(
    async (
      url: string,
      options: {
        method?: string;
        query?: Record<string, unknown>;
        json?: unknown;
      } = {},
    ) => {
      const [path, search] = url.split("?");
      const query: Record<string, string> = Object.fromEntries(
        new URLSearchParams(search),
      );
      for (const [key, value] of Object.entries(options.query ?? {})) {
        if (value !== undefined && value !== null) query[key] = String(value);
      }
      const method = options.method ?? "GET";
      const call: FakeCall = { path, method, query, json: options.json };
      calls.push(call);
      const key = method === "GET" ? path : `${method} ${path}`;
      const reply = replies.has(key) ? replies.get(key) : apiFailure(404);
      const body = typeof reply === "function" ? await reply(call) : reply;
      if (body instanceof Error) throw body;
      return body;
    },
  );
  return {
    request,
    calls,
    /** Calls of one path, newest last. */
    callsTo: (path: string, method = "GET") =>
      calls.filter((call) => call.path === path && call.method === method),
    reply: (entries: Record<string, Reply>) => {
      for (const [key, value] of Object.entries(entries)) {
        replies.set(key, value);
      }
    },
    reset: () => {
      calls.length = 0;
      replies.clear();
    },
  };
}
