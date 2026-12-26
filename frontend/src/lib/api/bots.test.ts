import { describe, expect, it } from "vitest";

import { apiError } from "@/components/admin/bots/testSupport";
import {
  apiErrorCode,
  retryAfterSeconds,
  safeSlackAuthorizeUrl,
} from "@/lib/api/bots";

describe("bots client helpers", () => {
  it("only accepts https slack.com authorize URLs", () => {
    expect(safeSlackAuthorizeUrl("https://slack.com/oauth/v2/authorize")).toBe(
      "https://slack.com/oauth/v2/authorize",
    );
    expect(safeSlackAuthorizeUrl("https://acme.slack.com/x")).toBe(
      "https://acme.slack.com/x",
    );
    expect(safeSlackAuthorizeUrl("http://slack.com/x")).toBeNull();
    expect(safeSlackAuthorizeUrl("https://slack.com.evil.io/x")).toBeNull();
    expect(safeSlackAuthorizeUrl("https://user:pw@slack.com/x")).toBeNull();
    expect(safeSlackAuthorizeUrl("javascript:alert(1)")).toBeNull();
    expect(safeSlackAuthorizeUrl("not a url")).toBeNull();
  });

  it("reads retry-after and error codes from API errors", () => {
    expect(retryAfterSeconds(apiError(429, { retry_after_seconds: 4.2 }))).toBe(
      5,
    );
    expect(
      retryAfterSeconds(apiError(429, { retry_after_seconds: -1 })),
    ).toBeNull();
    expect(
      retryAfterSeconds(apiError(500, { retry_after_seconds: 4 })),
    ).toBeNull();
    expect(retryAfterSeconds(new Error("x"))).toBeNull();
    expect(apiErrorCode(apiError(422, { code: "unknown_document" }))).toBe(
      "unknown_document",
    );
    expect(apiErrorCode(apiError(404))).toBe("not_found");
    expect(apiErrorCode("nope")).toBeNull();
  });
});
