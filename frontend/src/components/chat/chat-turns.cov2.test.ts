import { describe, expect, it } from "vitest";

import {
  activeThreadKey,
  buildTurnsFromSessionMessages,
  normalizeAgentCitation,
  toConfidenceCategory,
  toExportTurns,
  toNumberOrNull,
  toObject,
  toSessionDisplayTitle,
  toStringOrNull,
  toTurnResponseFromAgentRun,
  toTurnResponseFromHistoryMessage,
  toTurnResponseFromQuery,
} from "@/components/chat/chat-turns";
import { DRAFT_SESSION_KEY } from "@/components/chat/chat-types";

const cast = <T>(value: unknown) => value as T;

describe("primitive coercions", () => {
  it("only accepts plain objects", () => {
    expect(toObject({ a: 1 })).toEqual({ a: 1 });
    expect(toObject([1])).toEqual({});
    expect(toObject(null)).toEqual({});
    expect(toObject("x")).toEqual({});
  });

  it("trims strings and rejects blanks and non-strings", () => {
    expect(toStringOrNull("  hi ")).toBe("hi");
    expect(toStringOrNull("   ")).toBeNull();
    expect(toStringOrNull(4)).toBeNull();
  });

  it("rejects NaN and non-numbers", () => {
    expect(toNumberOrNull(0)).toBe(0);
    expect(toNumberOrNull(Number.NaN)).toBeNull();
    expect(toNumberOrNull("1")).toBeNull();
  });

  it("derives the thread key", () => {
    expect(activeThreadKey("s1")).toBe("s1");
    expect(activeThreadKey(null)).toBe(DRAFT_SESSION_KEY);
  });

  it.each([
    ["medium", 0.1, "medium"],
    [undefined, 0.8, "high"],
    [undefined, 0.5, "medium"],
    ["bogus", 0.49, "low"],
  ])("categorises %j at score %d as %s", (value, score, expected) => {
    expect(toConfidenceCategory(value, score)).toBe(expected);
  });
});

describe("toSessionDisplayTitle", () => {
  const thread = [{ question: "  First question " }] as never;

  it("prefers the session title, then the first question, then a default", () => {
    expect(toSessionDisplayTitle(" Named ", thread)).toBe("Named");
    expect(toSessionDisplayTitle(null, thread)).toBe("First question");
    expect(toSessionDisplayTitle("  ", [])).toBe("Untitled session");
  });
});

describe("normalizeAgentCitation", () => {
  it("maps fields and falls back from text_snippet to snippet", () => {
    expect(
      normalizeAgentCitation({
        document_id: " d1 ",
        chunk_id: "c1",
        filename: "a.pdf",
        page_number: 2,
        score: 0.9,
        snippet: " from snippet ",
        start_offset: 1,
        end_offset: 5,
      }),
    ).toMatchObject({
      document_id: "d1",
      chunk_id: "c1",
      filename: "a.pdf",
      page_number: 2,
      score: 0.9,
      text_snippet: "from snippet",
      similarity_score: null,
      start_offset: 1,
      end_offset: 5,
    });
  });

  it("uses empty ids when they are missing", () => {
    const citation = normalizeAgentCitation({});
    expect(citation.document_id).toBe("");
    expect(citation.chunk_id).toBe("");
    expect(citation.text_snippet).toBeNull();
  });
});

describe("toTurnResponseFromQuery", () => {
  it("defaults the optional fields", () => {
    const response = toTurnResponseFromQuery(
      cast({
        message_id: "m1",
        answer: "A",
        confidence_score: 0.7,
        confidence_category: "medium",
        not_found: false,
        created_at: "2026-01-01T00:00:00Z",
      }),
      "Scope X",
    );
    expect(response).toMatchObject({
      message_id: "m1",
      confidence_explanation: null,
      agreement_level: "full",
      conflict_detected: false,
      citations: [],
      debug: null,
      trust_metadata: null,
      scope_label: "Scope X",
      agent_run_id: null,
    });
  });

  it("keeps the values the API sent", () => {
    const response = toTurnResponseFromQuery(
      cast({
        message_id: "m1",
        answer: "A",
        confidence_score: 0.7,
        confidence_category: "high",
        confidence_explanation: { raw_score: 1 },
        not_found: true,
        citations: [{ document_id: "d" }],
        agreement_level: "partial",
        conflict_detected: true,
        created_at: "x",
      }),
    );
    expect(response.confidence_explanation).toEqual({ raw_score: 1 });
    expect(response.citations).toHaveLength(1);
    expect(response.agreement_level).toBe("partial");
    expect(response.scope_label).toBeNull();
  });
});

describe("toTurnResponseFromHistoryMessage", () => {
  const base = {
    message_id: "m1",
    role: "assistant",
    content: "Answer",
    created_at: "t",
  };

  it("defaults a message without scores or conflict data", () => {
    const response = toTurnResponseFromHistoryMessage(
      cast({ ...base, confidence_score: null, confidence_category: null }),
    );
    expect(response.confidence_score).toBe(0);
    expect(response.confidence_category).toBe("low");
    expect(response.citations).toEqual([]);
    expect(response.conflict_pairs).toEqual([]);
    expect(response.trust_metadata).toBeNull();
  });

  it("keeps conflict details only when a conflict was detected", () => {
    const message = {
      ...base,
      confidence_score: 0.9,
      confidence_category: "high",
      citations: [{ document_id: "d1" }],
      agreement_level: "conflicting",
      conflict_detected: true,
      conflict_summary: "They differ",
      conflicting_document_ids: ["a", 3, "b"],
      preferred_document_ids: ["a", null],
      conflict_pairs: [
        {
          document_id_a: "a",
          document_id_b: "b",
          topic: "leave",
          severity: "high",
        },
        {
          document_id_a: "a",
          document_id_b: "b",
          topic: "pay",
          severity: "weird",
        },
        { document_id_a: "a", document_id_b: "", topic: "x" },
        { document_id_a: "a", document_id_b: "b" },
        { document_id_a: "", document_id_b: "b", topic: "x" },
      ],
      trust_metadata: { schema_version: "1" },
    };
    const response = toTurnResponseFromHistoryMessage(cast(message));
    expect(response.agreement_level).toBe("conflicting");
    expect(response.conflict_summary).toBe("They differ");
    expect(response.conflicting_document_ids).toEqual(["a", "b"]);
    expect(response.preferred_document_ids).toEqual(["a"]);
    expect(response.conflict_pairs).toEqual([
      {
        document_id_a: "a",
        document_id_b: "b",
        topic: "leave",
        severity: "high",
      },
      {
        document_id_a: "a",
        document_id_b: "b",
        topic: "pay",
        severity: "medium",
      },
    ]);
    expect(response.trust_metadata).toEqual({ schema_version: "1" });

    const quiet = toTurnResponseFromHistoryMessage(
      cast({ ...message, conflict_detected: false }),
    );
    expect(quiet.conflicting_document_ids).toEqual([]);
    expect(quiet.conflict_pairs).toEqual([]);
  });

  it("reads the flags of the message, and of its trust data before them", () => {
    const flags = (message: Record<string, unknown>) => {
      const turn = toTurnResponseFromHistoryMessage(
        cast({ message_id: "m", content: "A", ...message }),
      );
      return [
        turn.not_found,
        turn.citation_validation_failed,
        turn.verification_failed,
      ];
    };
    const trust_metadata = {
      not_found: true,
      citation_validation_failed: true,
      verification_failed: true,
    };
    expect(flags({ trust_metadata })).toEqual([true, true, true]);
    expect(
      flags({
        not_found: false,
        citation_validation_failed: false,
        verification_failed: false,
        trust_metadata,
      }),
    ).toEqual([false, false, false]);
  });

  it("takes the sentence sources over from every kind of answer", () => {
    const sentence_sources = [{ start: 0, end: 1, citation_numbers: [1] }];
    expect(
      toTurnResponseFromHistoryMessage(
        cast({ message_id: "m", content: "A", sentence_sources }),
      ).sentence_sources,
    ).toBe(sentence_sources);
    expect(
      toTurnResponseFromQuery(
        cast({ answer: "A", citations: [], sentence_sources }),
      ).sentence_sources,
    ).toBe(sentence_sources);
    expect(
      toTurnResponseFromAgentRun(
        cast({ run_id: "r", outcome: { answer: "A", sentence_sources } }),
      ).sentence_sources,
    ).toBe(sentence_sources);
  });

  it("treats malformed conflict fields as empty", () => {
    const response = toTurnResponseFromHistoryMessage(
      cast({
        ...base,
        agreement_level: "partial",
        conflict_detected: true,
        conflict_summary: 5,
        conflicting_document_ids: "nope",
        preferred_document_ids: "nope",
        conflict_pairs: "nope",
      }),
    );
    expect(response.agreement_level).toBe("partial");
    expect(response.conflict_summary).toBeNull();
    expect(response.conflicting_document_ids).toEqual([]);
    expect(response.conflict_pairs).toEqual([]);
  });
});

describe("toTurnResponseFromAgentRun", () => {
  it("builds a completed run with citations and a derived category", () => {
    const response = toTurnResponseFromAgentRun(
      cast({
        run_id: "run-1",
        status: "completed",
        error: null,
        outcome: {
          answer: "Agent answer",
          citations: [{ document_id: "d1", chunk_id: "c1", snippet: "s" }],
          confidence: { score: 0.85 },
          not_found: false,
          mode: "answer",
        },
      }),
    );
    expect(response).toMatchObject({
      message_id: "run-1",
      answer: "Agent answer",
      confidence_score: 0.85,
      confidence_category: "high",
      agent_run_status: "completed",
      agent_mode: "answer",
      agent_run_error: null,
    });
    expect(response.citations[0].text_snippet).toBe("s");
  });

  it("falls back to the error message, then a default answer", () => {
    const failed = toTurnResponseFromAgentRun(
      cast({
        run_id: "run-2",
        status: "failed",
        error: { message: "Tool budget exhausted" },
        outcome: null,
      }),
    );
    expect(failed.answer).toBe("Tool budget exhausted");
    expect(failed.agent_run_error).toEqual({
      message: "Tool budget exhausted",
    });
    expect(failed.citations).toEqual([]);
    expect(failed.confidence_score).toBe(0);
    expect(failed.agent_mode).toBeNull();

    const empty = toTurnResponseFromAgentRun(
      cast({ run_id: "run-3", status: "completed", outcome: {} }),
    );
    expect(empty.answer).toBe("No answer was generated.");
    expect(empty.agent_run_error).toBeNull();
  });
});

describe("export and history turns", () => {
  const user = (content: string) => ({
    message_id: `u-${content}`,
    role: "user",
    content,
    created_at: "t",
  });
  const assistant = (id: string) => ({
    message_id: id,
    role: "assistant",
    content: `A-${id}`,
    created_at: "t",
  });

  it("pairs assistant messages with the preceding question and skips other roles", () => {
    const turns = buildTurnsFromSessionMessages(
      cast([
        assistant("a0"),
        user("Q1"),
        {
          message_id: "s",
          role: "system",
          content: "ignored",
          created_at: "t",
        },
        assistant("a1"),
        assistant("a2"),
      ]),
    );
    expect(turns.map((t) => [t.question, t.response.message_id])).toEqual([
      ["Question unavailable.", "a0"],
      ["Q1", "a1"],
      ["Question unavailable.", "a2"],
    ]);
  });

  it("maps turns to export rows", () => {
    const turns = buildTurnsFromSessionMessages(
      cast([user("Q"), assistant("a")]),
    );
    expect(toExportTurns(turns)).toEqual([
      { question: "Q", answer: "A-a", citations: [], created_at: "t" },
    ]);
  });
});
