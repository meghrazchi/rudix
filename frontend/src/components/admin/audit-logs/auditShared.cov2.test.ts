import { describe, expect, it } from "vitest";

import {
  buildExportFilename,
  buildRelatedLinks,
  formatTimestamp,
  getActorLabel,
  normalizeStringArray,
  resultPillClass,
  summarizeBeforeAfter,
  trimToNull,
} from "@/components/admin/audit-logs/auditShared";

const t = ((key: string) => `t:${key}`) as never;

function event(overrides: Record<string, unknown>) {
  return {
    document_id: null,
    collection_id: null,
    session_id: null,
    resource_type: "other",
    resource_id: null,
    user_id: null,
    metadata: {},
    ...overrides,
  } as never;
}

describe("auditShared helpers", () => {
  it("trims strings to null", () => {
    expect(trimToNull(undefined)).toBeNull();
    expect(trimToNull(null)).toBeNull();
    expect(trimToNull("   ")).toBeNull();
    expect(trimToNull(" a ")).toBe("a");
  });

  it("formats valid timestamps and returns invalid ones unchanged", () => {
    expect(formatTimestamp("not a date")).toBe("not a date");
    expect(formatTimestamp("2026-05-14T12:00:00Z")).toBe(
      new Date("2026-05-14T12:00:00Z").toLocaleString(),
    );
  });

  it("builds export filenames", () => {
    expect(buildExportFilename("csv", "2026-01-01", "2026-01-31")).toBe(
      "audit-logs-2026-01-01-2026-01-31.csv",
    );
  });

  it("normalizes string arrays", () => {
    expect(normalizeStringArray("nope")).toEqual([]);
    expect(normalizeStringArray([" a ", 5, "", "  ", "b"])).toEqual(["a", "b"]);
  });

  it("summarizes before/after from alternative keys and null values", () => {
    expect(summarizeBeforeAfter({})).toEqual({
      before: null,
      after: null,
      changedFields: [],
    });
    expect(
      summarizeBeforeAfter({
        previous_value: 1,
        next_value: 2,
        changed_fields: ["a"],
        changed_field_names: ["b", 3],
      }),
    ).toEqual({ before: 1, after: 2, changedFields: ["a", "b"] });
    expect(
      summarizeBeforeAfter({ before_summary: null, after: undefined }),
    ).toEqual({ before: null, after: null, changedFields: [] });
    expect(
      summarizeBeforeAfter({ before_summary: "x", before: "y" }).before,
    ).toBe("x");
  });

  it("styles result pills", () => {
    expect(resultPillClass("success")).toContain("emerald");
    expect(resultPillClass("failure")).toContain("rose");
    expect(resultPillClass("unknown")).toContain("slate");
    expect(resultPillClass(null as never)).toContain("slate");
  });

  it("derives related links from explicit ids and from the resource", () => {
    expect(buildRelatedLinks(event({}), t)).toEqual([]);
    expect(
      buildRelatedLinks(
        event({
          document_id: " d 1 ",
          collection_id: "c1",
          session_id: "s&1",
        }),
        t,
      ),
    ).toEqual([
      { href: "/documents/d%201", label: "t:openDocument" },
      { href: "/collections", label: "t:openCollections" },
      { href: "/chat?session_id=s%261", label: "t:openChatSession" },
    ]);
    expect(
      buildRelatedLinks(
        event({ resource_type: "document", resource_id: "d9" }),
        t,
      ),
    ).toEqual([{ href: "/documents/d9", label: "t:openDocument" }]);
    expect(
      buildRelatedLinks(
        event({ resource_type: "collection", resource_id: "c9" }),
        t,
      ),
    ).toEqual([{ href: "/collections", label: "t:openCollections" }]);
    expect(
      buildRelatedLinks(
        event({ resource_type: "chat_session", resource_id: "s9" }),
        t,
      ),
    ).toEqual([{ href: "/chat?session_id=s9", label: "t:openChatSession" }]);
    expect(
      buildRelatedLinks(
        event({ resource_type: "chat_session", resource_id: "  " }),
        t,
      ),
    ).toEqual([]);
  });

  it("labels actors by id, then email, then the system label", () => {
    expect(getActorLabel(event({ user_id: "u1" }), "System")).toBe("u1");
    expect(
      getActorLabel(event({ metadata: { actor_email: "a@x.test" } }), "System"),
    ).toBe("a@x.test");
    expect(
      getActorLabel(event({ metadata: { actor_email: "  " } }), "System"),
    ).toBe("System");
    expect(
      getActorLabel(event({ metadata: { actor_email: 5 } }), "System"),
    ).toBe("System");
  });
});
