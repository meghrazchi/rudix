import { describe, expect, it, vi } from "vitest";

import { ApiClientError } from "@/lib/api/errors";
import {
  STEP_UP_HEADER,
  StepUpCancelledError,
  isStepUpCancelledError,
  isStepUpRequiredError,
  isStepUpRequiresMfaError,
  withStepUpRetry,
} from "@/lib/auth/step-up";
import { apiRequest } from "@/lib/api/request";
import {
  currentStepUpToken,
  runWithStepUpToken,
} from "@/lib/auth/step-up-context";

function apiError(status: number, code: string): ApiClientError {
  return new ApiClientError({
    status,
    code,
    message: code,
    details: null,
    requestId: null,
    userMessage: code,
    actionMessage: null,
    retryable: false,
  });
}

function headerOf(): string | null {
  return currentStepUpToken();
}

describe("step-up retry (R09-02)", () => {
  it("prompts on step_up_required and retries once with the header", async () => {
    const seen: Array<string | null> = [];
    const action = vi.fn(async () => {
      seen.push(headerOf());
      if (seen.length === 1) throw apiError(403, "step_up_required");
      return "done";
    });
    const prompt = vi.fn(async () => "token-1");

    await expect(withStepUpRetry(action, prompt)).resolves.toBe("done");
    expect(prompt).toHaveBeenCalledTimes(1);
    expect(seen).toEqual([null, "token-1"]);
    // The token never leaks into later requests.
    expect(headerOf()).toBeNull();
  });

  it("does not retry a second time when the retry is refused too", async () => {
    const action = vi.fn(async () => {
      throw apiError(403, "step_up_required");
    });
    const prompt = vi.fn(async () => "token-1");
    await expect(withStepUpRetry(action, prompt)).rejects.toMatchObject({
      code: "step_up_required",
    });
    expect(action).toHaveBeenCalledTimes(2);
    expect(prompt).toHaveBeenCalledTimes(1);
  });

  it("rejects StepUpCancelledError when the prompt is cancelled", async () => {
    const action = vi.fn(async () => {
      throw apiError(403, "step_up_required");
    });
    const error = await withStepUpRetry(action, async () => null).catch(
      (caught: unknown) => caught,
    );
    expect(isStepUpCancelledError(error)).toBe(true);
    expect(action).toHaveBeenCalledTimes(1);
  });

  it("passes other errors through without prompting", async () => {
    const prompt = vi.fn(async () => "token");
    await expect(
      withStepUpRetry(async () => {
        throw apiError(403, "forbidden");
      }, prompt),
    ).rejects.toMatchObject({ code: "forbidden" });
    expect(prompt).not.toHaveBeenCalled();
  });

  it("classifies step-up errors", () => {
    expect(isStepUpRequiredError(apiError(403, "step_up_required"))).toBe(true);
    expect(isStepUpRequiredError(apiError(401, "step_up_required"))).toBe(
      false,
    );
    expect(
      isStepUpRequiresMfaError(apiError(403, "step_up_requires_mfa")),
    ).toBe(true);
    expect(isStepUpCancelledError(new StepUpCancelledError())).toBe(true);
    expect(isStepUpCancelledError(new Error("x"))).toBe(false);
  });

  it("attaches the header to the request started inside, keeps an explicit one", async () => {
    const fetchMock = vi.fn().mockImplementation(
      async () =>
        new Response("{}", {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const sent = () =>
      new Headers(
        (fetchMock.mock.calls.at(-1)?.[1] as RequestInit).headers,
      ).get(STEP_UP_HEADER);
    const plain = { attachAuth: false, retry: false } as const;

    await runWithStepUpToken("outer", () =>
      apiRequest("http://api.test/a", plain),
    );
    expect(sent()).toBe("outer");
    await runWithStepUpToken("outer", () =>
      apiRequest("http://api.test/b", {
        ...plain,
        headers: { [STEP_UP_HEADER]: "explicit" },
      }),
    );
    expect(sent()).toBe("explicit");
    await apiRequest("http://api.test/c", plain);
    expect(sent()).toBeNull();
    expect(headerOf()).toBeNull();
    vi.unstubAllGlobals();
  });
});
