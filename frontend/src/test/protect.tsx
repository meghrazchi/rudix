import { screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, vi } from "vitest";
import type { ReactElement } from "react";

import type { ApiRequestOptions } from "@/lib/api/request";
import { ApiClientError, type ApiErrorCode } from "@/lib/api/errors";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { renderWithProviders } from "@/test/render";

// A small backend for the tests of the Protect area: a test sets the answer of
// a route, and reads the requests that were sent. A file that uses it mocks
// `@/lib/api/request` with `serve` and `@/lib/use-permissions` with `granted`.

type Call = {
  method: string;
  path: string;
  query?: Record<string, unknown>;
  json?: unknown;
  headers?: unknown;
};
type Answer = unknown | ((call: Call) => unknown);

export const calls: Call[] = [];
export const granted = new Set<string>();
const answers = new Map<string, Answer>();

export const OWNER: AuthenticatedSession = {
  userId: "user-me",
  email: "me@example.com",
  role: "owner",
  organizationId: "org-1",
  organizationName: "Org",
};

/** `route` is "METHOD /path"; the last answer that was set wins. */
export function answer(route: string, value: Answer): void {
  answers.set(route, value);
}

export async function serve(
  path: string,
  options: ApiRequestOptions = {},
): Promise<unknown> {
  const call: Call = {
    method: options.method ?? "GET",
    path,
    query: options.query,
    json: options.json,
    headers: options.headers,
  };
  calls.push(call);
  const route = `${call.method} ${path}`;
  if (!answers.has(route)) throw new Error(`No answer for ${route}`);
  const value = answers.get(route);
  const result = typeof value === "function" ? await value(call) : value;
  if (result instanceof Error) throw result;
  return result;
}

export function sent(route: string): Call[] {
  return calls.filter((call) => `${call.method} ${call.path}` === route);
}

export function apiError(status: number, code = "unknown"): ApiClientError {
  return new ApiClientError({
    status,
    code: code as ApiErrorCode,
    message: "raw backend text",
    details: null,
    requestId: "req-1",
    userMessage: "safe text",
    actionMessage: null,
    retryable: false,
  });
}

export function renderProtect(
  ui: ReactElement,
  session: AuthenticatedSession | null = OWNER,
) {
  return renderWithProviders(ui, { session });
}

/** Resets the backend, grants every permission, and fails on a missing text. */
export function setUpProtectBackend(): void {
  beforeEach(() => {
    calls.length = 0;
    answers.clear();
    granted.clear();
    for (const name of ["view", "manage", "view_content"]) {
      granted.add(`ai_security:${name}`);
    }
    vi.spyOn(console, "error");
  });
  afterEach(() => {
    const problems = vi
      .mocked(console.error)
      .mock.calls.map((args) => String(args[0]))
      .filter((text) => /MISSING_MESSAGE|FORMATTING_ERROR|INVALID/.test(text));
    vi.mocked(console.error).mockRestore();
    expect(problems).toEqual([]);
  });
}

/** The open dialog, once it has taken the focus. */
export async function findDialog(): Promise<HTMLElement> {
  const dialog = await screen.findByRole("dialog");
  await waitFor(() =>
    expect(dialog).toContainElement(document.activeElement as HTMLElement),
  );
  return dialog;
}
