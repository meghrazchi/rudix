import { describe, expect, it } from "vitest";

import {
  formatAuditStatusLabel,
  getAuditResultFilter,
  getAuditStatusCode,
  getAuditStatusFilter,
  matchesAuditResultFilter,
  matchesAuditStatusFilter,
  sanitizeAuditMetadata,
} from "@/lib/admin-audit";

function event(metadata: unknown, result: unknown = "other") {
  return { metadata, result } as never;
}

describe("sanitizeAuditMetadata", () => {
  it("redacts sensitive keys at any depth and keeps scalars", () => {
    const out = sanitizeAuditMetadata({
      user: "u1",
      count: 3,
      ok: true,
      nothing: null,
      Authorization: "Bearer abc",
      nested: { api_key: "k", apiKey: "k2", "api-key": "k3", safe: "yes" },
      list: [{ session_id: "s", note: "n" }],
    });
    expect(out).toEqual({
      user: "u1",
      count: 3,
      ok: true,
      nothing: null,
      Authorization: "[redacted]",
      nested: {
        api_key: "[redacted]",
        apiKey: "[redacted]",
        "api-key": "[redacted]",
        safe: "yes",
      },
      list: [{ session_id: "[redacted]", note: "n" }],
    });
  });

  it("truncates long strings, big arrays and wide objects", () => {
    const out = sanitizeAuditMetadata({
      long: "x".repeat(500),
      arr: Array.from({ length: 45 }, (_, i) => i),
      ...Object.fromEntries(Array.from({ length: 50 }, (_, i) => [`k${i}`, i])),
    });
    expect((out.long as string).length).toBe(401);
    expect((out.long as string).endsWith("…")).toBe(true);
    const arr = out.arr as unknown[];
    expect(arr).toHaveLength(41);
    expect(arr[40]).toBe("[truncated 5 items]");
    expect(out.__truncated_keys__).toBe("[truncated 12 keys]");
  });

  it("stops at the maximum depth and stringifies exotic values", () => {
    let deep: Record<string, unknown> = { leaf: "end" };
    for (let i = 0; i < 8; i += 1) {
      deep = { child: deep };
    }
    let cursor: unknown = sanitizeAuditMetadata(deep);
    for (let i = 0; i < 7; i += 1) {
      cursor = (cursor as Record<string, unknown>).child;
    }
    expect(cursor).toBe("[max depth]");
    const out = sanitizeAuditMetadata({
      big: BigInt(5),
      sym: Symbol("s"),
      fn: () => 1,
    });
    expect(out.big).toBe("5");
    expect(out.sym).toBe("Symbol(s)");
    expect(typeof out.fn).toBe("string");
  });
});

describe("getAuditStatusCode", () => {
  it("reads numeric and string status fields in priority order", () => {
    expect(getAuditStatusCode({ status_code: 404.9 })).toBe(404);
    expect(getAuditStatusCode({ http_status: "502" })).toBe(502);
    expect(getAuditStatusCode({ statusCode: 200 })).toBe(200);
    expect(getAuditStatusCode({ status_code: "bad", http_status: 301 })).toBe(
      301,
    );
    expect(getAuditStatusCode({ status_code: Number.NaN })).toBeNull();
    expect(
      getAuditStatusCode({ status_code: Infinity, statusCode: "x" }),
    ).toBeNull();
    expect(getAuditStatusCode({ status_code: {} })).toBeNull();
    expect(getAuditStatusCode({})).toBeNull();
  });
});

describe("audit status and result filters", () => {
  it.each([
    [{ status_code: 200 }, "success"],
    [{ status_code: 399 }, "success"],
    [{ status_code: 404 }, "client_error"],
    [{ status_code: 500 }, "server_error"],
    [{ status_code: 100 }, "unknown"],
    [{}, "unknown"],
  ])("classifies %j status as %s", (metadata, expected) => {
    expect(getAuditStatusFilter(event(metadata))).toBe(expected);
  });

  it("treats missing metadata as unknown", () => {
    expect(getAuditStatusFilter(event(undefined))).toBe("unknown");
    expect(getAuditResultFilter(event(null))).toBe("unknown");
  });

  it.each([
    ["success", {}, "success"],
    ["failure", {}, "failure"],
    ["unknown", { status_code: 200 }, "unknown"],
    ["other", { status_code: 204 }, "success"],
    ["other", { status_code: 503 }, "failure"],
    ["other", { status_code: 150 }, "unknown"],
    [undefined, {}, "unknown"],
  ])("result %s with %j resolves to %s", (result, metadata, expected) => {
    expect(getAuditResultFilter(event(metadata, result))).toBe(expected);
  });

  it("matches filters, with all matching everything", () => {
    const failed = event({ status_code: 500 }, "failure");
    expect(matchesAuditStatusFilter(failed, "all")).toBe(true);
    expect(matchesAuditStatusFilter(failed, "server_error")).toBe(true);
    expect(matchesAuditStatusFilter(failed, "success")).toBe(false);
    expect(matchesAuditResultFilter(failed, "all")).toBe(true);
    expect(matchesAuditResultFilter(failed, "failure")).toBe(true);
    expect(matchesAuditResultFilter(failed, "success")).toBe(false);
  });

  it("labels status filters", () => {
    expect(formatAuditStatusLabel("success")).toBe("Success");
    expect(formatAuditStatusLabel("client_error")).toBe("Client error");
    expect(formatAuditStatusLabel("server_error")).toBe("Server error");
    expect(formatAuditStatusLabel("unknown")).toBe("Unknown");
  });
});
