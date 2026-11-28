import { describe, expect, it } from "vitest";

import { readLegacySessionParams, safeNextPath } from "@/lib/sso-callback";

describe("safeNextPath", () => {
  it.each([
    ["/documents/1", "/documents/1"],
    ["/chat?x=1#y", "/chat?x=1#y"],
    ["https://evil.example/", "/dashboard"],
    ["//evil.example/", "/dashboard"],
    ["/\\evil.example", "/dashboard"],
    ["javascript:alert(1)", "/dashboard"],
    ["/\t/evil.example", "/dashboard"],
    ["relative", "/dashboard"],
    ["", "/dashboard"],
    [null, "/dashboard"],
    [undefined, "/dashboard"],
    [`/${"a".repeat(3000)}`, "/dashboard"],
  ])("%s -> %s", (value, expected) => {
    expect(safeNextPath(value)).toBe(expected);
  });
});

describe("readLegacySessionParams", () => {
  it("returns null when the session is incomplete", () => {
    expect(
      readLegacySessionParams(new URLSearchParams("status=ok")),
    ).toBeNull();
  });

  it("reads the legacy session and defaults unknown roles to member", () => {
    const session = readLegacySessionParams(
      new URLSearchParams(
        "access_token=t&user_id=u&email=e@x.example&role=superuser",
      ),
    );
    expect(session).toEqual({
      userId: "u",
      email: "e@x.example",
      role: "member",
      organizationId: null,
      organizationName: null,
      accessToken: "t",
      refreshToken: null,
    });
  });
});
