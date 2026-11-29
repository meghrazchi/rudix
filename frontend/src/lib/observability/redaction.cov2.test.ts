import { describe, expect, it } from "vitest";

import {
  observabilityRedactionConstants as C,
  redactObservabilityRecord,
  redactObservabilityValue,
  scrubSentryBreadcrumb,
  scrubSentryEvent,
  scrubText,
  stripUrlSecrets,
} from "@/lib/observability/redaction";

describe("redactObservabilityValue", () => {
  it("passes primitives and clamps long strings", () => {
    expect(redactObservabilityValue(5)).toBe(5);
    expect(redactObservabilityValue(true)).toBe(true);
    expect(redactObservabilityValue(null)).toBeNull();
    expect(redactObservabilityValue("short")).toBe("short");
    expect(redactObservabilityValue("x".repeat(300))).toBe(
      `${"x".repeat(240)}…`,
    );
  });

  it("stringifies bigint, functions, dates and unknown types", () => {
    expect(redactObservabilityValue(BigInt(12))).toBe("12");
    expect(redactObservabilityValue(() => 1)).toBe("[Function]");
    expect(redactObservabilityValue(new Date("2026-01-02T00:00:00Z"))).toBe(
      "2026-01-02T00:00:00.000Z",
    );
    expect(redactObservabilityValue(undefined)).toBe("undefined");
    expect(redactObservabilityValue(Symbol("s"))).toBe("Symbol(s)");
  });

  it("omits undefined object fields instead of stringifying them", () => {
    expect(
      redactObservabilityValue({ release: undefined, env: "prod" }),
    ).toEqual({ env: "prod" });
  });

  it("truncates beyond the max depth", () => {
    const deep = { a: { b: { c: { d: { e: { f: "x" } } } } } };
    const out = redactObservabilityValue(deep) as Record<string, unknown>;
    const e = (
      (
        ((out.a as Record<string, unknown>).b as Record<string, unknown>)
          .c as Record<string, unknown>
      ).d as Record<string, unknown>
    ).e;
    expect(e).toBe(C.TRUNCATED_VALUE);
  });

  it("caps array items and marks the overflow", () => {
    const out = redactObservabilityValue(
      Array.from({ length: 30 }, (_, i) => i),
    ) as unknown[];
    expect(out).toHaveLength(26);
    expect(out[25]).toBe("[+5 items]");
    expect(redactObservabilityValue([1, 2])).toEqual([1, 2]);
  });

  it("caps object keys and flags circular references", () => {
    const big: Record<string, number> = {};
    for (let i = 0; i < 45; i += 1) big[`k${i}`] = i;
    const out = redactObservabilityValue(big) as Record<string, unknown>;
    expect(Object.keys(out)).toHaveLength(41);
    expect(out.__truncated__).toBe(true);

    const circ: Record<string, unknown> = { name: "n" };
    circ.self = circ;
    const res = redactObservabilityValue(circ) as Record<string, unknown>;
    expect(res.self).toBe(C.CIRCULAR_VALUE);
  });
});

describe("redactObservabilityRecord", () => {
  it("returns an empty object for nullish input", () => {
    expect(redactObservabilityRecord(null)).toEqual({});
    expect(redactObservabilityRecord(undefined)).toEqual({});
  });

  it("redacts sensitive keys", () => {
    expect(redactObservabilityRecord({ password: "p", ok: "fine" })).toEqual({
      password: C.REDACTED_VALUE,
      ok: "fine",
    });
  });

  it("returns an empty object when the redacted result is not a plain object", () => {
    expect(
      redactObservabilityRecord([] as unknown as Record<string, unknown>),
    ).toEqual({});
  });
});

describe("stripUrlSecrets and scrubText", () => {
  it("cuts query strings and fragments", () => {
    expect(stripUrlSecrets("https://a.test/p?token=1")).toBe(
      "https://a.test/p",
    );
    expect(stripUrlSecrets("/p#frag")).toBe("/p");
    expect(stripUrlSecrets("/plain")).toBe("/plain");
  });

  it("masks urls, bearer tokens, jwts and emails in text", () => {
    const text =
      "GET https://a.test/reset?token=abc and /x#y Bearer abc.def " +
      "eyJhbGciOi.eyJzdWIi.sig mail bob@example.com";
    const out = scrubText(text);
    expect(out).toContain("https://a.test/reset");
    expect(out).not.toContain("token=abc");
    expect(out).not.toContain("#y");
    expect(out).toContain(`Bearer ${C.REDACTED_VALUE}`);
    expect(out).not.toContain("eyJhbGciOi");
    expect(out).toContain("[email]");
    expect(out).not.toContain("bob@example.com");
  });
});

describe("scrubSentryBreadcrumb", () => {
  it("drops console and ui breadcrumbs", () => {
    expect(scrubSentryBreadcrumb({ category: "console" })).toBeNull();
    expect(scrubSentryBreadcrumb({ category: "ui.click" })).toBeNull();
  });

  it("scrubs message and data", () => {
    const out = scrubSentryBreadcrumb({
      category: "fetch",
      message: "to a@b.co",
      data: { url: "see x@y.org", token: "t" },
    }) as Record<string, unknown>;
    expect(out.message).toBe("to [email]");
    expect(out.data).toEqual({ url: "see [email]", token: C.REDACTED_VALUE });
  });

  it("keeps crumbs without message, data or category", () => {
    expect(scrubSentryBreadcrumb({ level: "info" })).toEqual({ level: "info" });
    expect(
      (
        scrubSentryBreadcrumb({ category: "x", data: "str" }) as {
          data: unknown;
        }
      ).data,
    ).toBeUndefined();
  });
});

describe("scrubSentryEvent", () => {
  it("removes user, trims request and scrubs text fields", () => {
    const out = scrubSentryEvent({
      user: { email: "a@b.co" },
      request: { url: "https://a.test/x?y=1", headers: { cookie: "c" } },
      message: "hello a@b.co",
      culprit: "/p?q=1",
      transaction: 5,
    }) as Record<string, unknown>;
    expect(out.user).toBeUndefined();
    expect(out.request).toEqual({ url: "https://a.test/x" });
    expect(out.message).toBe("hello [email]");
    expect(out.culprit).toBe("/p");
    expect(out.transaction).toBe(5);
  });

  it("drops a request without a url", () => {
    const out = scrubSentryEvent({ request: { method: "GET" } }) as Record<
      string,
      unknown
    >;
    expect(out.request).toBeUndefined();
  });

  it("scrubs exception values and frames", () => {
    const out = scrubSentryEvent({
      exception: {
        values: [
          {
            value: "fail for u@v.io",
            stacktrace: {
              frames: [
                {
                  filename: "https://a.test/app.js?v=1",
                  abs_path: "/a/b.js#x",
                  vars: { secret: "s" },
                  lineno: 3,
                },
                { filename: 4 },
                "not-a-record",
              ],
            },
          },
          "plain",
          { value: 1, stacktrace: { frames: "none" } },
        ],
      },
    }) as {
      exception: { values: Array<Record<string, unknown>> };
    };
    const first = out.exception.values[0] as {
      value: string;
      stacktrace: { frames: unknown[] };
    };
    expect(first.value).toBe("fail for [email]");
    expect(first.stacktrace.frames[0]).toEqual({
      filename: "https://a.test/app.js",
      abs_path: "/a/b.js",
      lineno: 3,
    });
    expect(first.stacktrace.frames[1]).toEqual({ filename: 4 });
    expect(first.stacktrace.frames[2]).toBe("not-a-record");
    expect(out.exception.values[1]).toBe("plain");
    expect(out.exception.values[2]).toEqual({
      value: 1,
      stacktrace: { frames: "none" },
    });
  });

  it("leaves a non-array exception untouched", () => {
    const out = scrubSentryEvent({ exception: { values: "x" } }) as Record<
      string,
      unknown
    >;
    expect(out.exception).toEqual({ values: "x" });
  });

  it("filters breadcrumbs and scrubs extra, contexts and tags", () => {
    const out = scrubSentryEvent({
      breadcrumbs: [
        { category: "console" },
        { category: "http", message: "m@n.co" },
        "bad",
      ],
      extra: { prompt: "secret prompt", list: ["a@b.co", 1, { n: "c@d.io" }] },
      contexts: { k: "v" },
      tags: [1],
    }) as Record<string, unknown>;
    expect(out.breadcrumbs).toEqual([{ category: "http", message: "[email]" }]);
    expect(out.extra).toEqual({
      prompt: C.REDACTED_VALUE,
      list: ["[email]", 1, { n: "[email]" }],
    });
    expect(out.contexts).toEqual({ k: "v" });
    expect(out.tags).toBeUndefined();
  });

  it("passes through events with no sensitive sections", () => {
    expect(scrubSentryEvent({ level: "error" })).toEqual({ level: "error" });
  });
});
