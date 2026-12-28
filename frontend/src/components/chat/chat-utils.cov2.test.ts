import { afterEach, describe, expect, it, vi } from "vitest";

import {
  buildCitationDocumentHref,
  citationFreshnessLabel,
} from "@/components/chat/chat-citations";
import {
  buildConnectorRootChips,
  formatConnectorSourceRoots,
} from "@/components/chat/chat-connectors";
import { formatDate } from "@/components/chat/chat-format";
import { toConversationOrder } from "@/components/chat/chat-history";
import {
  agentRunStatusClass,
  buildChatPipelineHref,
  replaceSessionParamInUrl,
} from "@/components/chat/chat-session-utils";
import { parsePositiveIntegerEnv } from "@/components/chat/chat-types";
import type { ConnectorConnectionSummary } from "@/lib/api/connectors";
import { connectorProviderName } from "@/lib/connector-provider-names";

afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

describe("connector source roots", () => {
  it("returns no roots for confluence without space keys", () => {
    expect(formatConnectorSourceRoots("confluence", {})).toEqual([]);
    expect(
      formatConnectorSourceRoots("confluence", { space_keys: [" ENG ", ""] }),
    ).toEqual(["ENG"]);
  });

  it("merges google drive folder and drive ids, ignoring non-arrays", () => {
    expect(
      formatConnectorSourceRoots("google_drive", {
        folder_ids: ["f1", " "],
        drive_ids: ["d1"],
      }),
    ).toEqual(["f1", "d1"]);
    expect(
      formatConnectorSourceRoots("google_drive", {
        folder_ids: "nope",
        drive_ids: 5,
      }),
    ).toEqual([]);
  });

  it("returns nothing for other providers or non-array values", () => {
    expect(formatConnectorSourceRoots("jira", { space_keys: ["A"] })).toEqual(
      [],
    );
    expect(
      formatConnectorSourceRoots("confluence", { space_keys: "ENG" }),
    ).toEqual([]);
  });

  it("labels providers", () => {
    expect(connectorProviderName("confluence")).toBe("Confluence");
    expect(connectorProviderName("google_drive")).toBe("Google Drive");
    expect(connectorProviderName("sharepoint_online")).toBe(
      "Sharepoint Online",
    );
  });

  it("builds root chips and tolerates a missing auth config", () => {
    const connection = {
      id: "c1",
      provider_key: "confluence",
      auth_config: { space_keys: ["ENG"] },
    } as unknown as ConnectorConnectionSummary;
    expect(buildConnectorRootChips(connection)).toEqual([
      { id: "c1:ENG", label: "ENG" },
    ]);
    expect(
      buildConnectorRootChips({
        ...connection,
        auth_config: null,
      } as unknown as ConnectorConnectionSummary),
    ).toEqual([]);
  });
});

describe("parsePositiveIntegerEnv", () => {
  it("uses the fallback for missing, non-numeric and non-positive values", () => {
    expect(parsePositiveIntegerEnv(undefined, 7)).toBe(7);
    expect(parsePositiveIntegerEnv("", 7)).toBe(7);
    expect(parsePositiveIntegerEnv("abc", 7)).toBe(7);
    expect(parsePositiveIntegerEnv("0", 7)).toBe(7);
    expect(parsePositiveIntegerEnv("-3", 7)).toBe(7);
  });

  it("parses positive integers", () => {
    expect(parsePositiveIntegerEnv("42", 7)).toBe(42);
  });
});

describe("chat session utils", () => {
  it("styles failed and cancelled agent runs as errors", () => {
    expect(agentRunStatusClass("failed")).toContain("text-app-danger");
    expect(agentRunStatusClass("cancelled")).toContain("text-app-danger");
  });

  it("has no pipeline link without any identifiers", () => {
    const response = {
      message_id: "  ",
      debug: null,
      citations: [{ document_id: "" }],
    } as never;
    expect(buildChatPipelineHref(response)).toBeNull();
  });

  it("links with only a citation document id", () => {
    const response = {
      message_id: "",
      debug: null,
      citations: [{ document_id: "doc-1" }],
    } as never;
    const href = buildChatPipelineHref(response);
    expect(href).toContain("doc-1");
    expect(href).not.toContain("chatMessageId");
  });

  it("reads the run id and type from trimmed debug strings", () => {
    const response = {
      message_id: "m1",
      debug: { run_id: "  run-7  ", run_type: "chat.answer" },
      citations: [],
    } as never;
    const href = buildChatPipelineHref(response);
    expect(href).toContain("run-7");
    expect(href).toContain("m1");
  });

  it("sets and removes the session_id URL parameter", () => {
    replaceSessionParamInUrl("s-1");
    expect(window.location.search).toBe("?session_id=s-1");
    replaceSessionParamInUrl(null);
    expect(window.location.search).toBe("");
    // The question of a link is asked by now.
    window.history.replaceState(null, "", "/chat?question=Why");
    replaceSessionParamInUrl("s-1");
    expect(window.location.search).toBe("?session_id=s-1");
  });

  it("does nothing on the server, where there is no address bar", () => {
    vi.stubGlobal("window", undefined);
    try {
      expect(() => replaceSessionParamInUrl("s-1")).not.toThrow();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("chat history ordering", () => {
  it("sorts unknown roles after user and assistant at the same timestamp", () => {
    const at = "2026-01-01T00:00:00Z";
    const mk = (id: string, role: string) =>
      ({ id, role, created_at: at }) as never;
    const ordered = toConversationOrder([
      mk("sys", "system"),
      mk("asst", "assistant"),
      mk("usr", "user"),
      mk("sys2", "tool"),
    ]) as unknown as Array<{ id: string }>;
    expect(ordered.map((m) => m.id)).toEqual(["usr", "asst", "sys2", "sys"]);
  });
});

describe("chat format and citations edges", () => {
  it("returns the raw value when a date cannot be formatted", () => {
    vi.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new Error("locale");
    });
    expect(formatDate("2026-01-01")).toBe("2026-01-01");
  });

  it("builds a document href with chunk and page", () => {
    expect(
      buildCitationDocumentHref({
        document_id: "d/1",
        chunk_id: "c1",
        page_number: 0,
      } as never),
    ).toBe("/documents/d%2F1?chunk_id=c1&page=0&back=%2Fchat");
  });

  it("labels a citation by its trust status when not otherwise reviewed", () => {
    expect(
      citationFreshnessLabel({
        document_id: "d",
        doc_review_status: "pending_review",
      } as never)?.label,
    ).toBe("pending review");
  });
});
