import { describe, expect, it } from "vitest";

import {
  buildErrorRows,
  buildLifecycleTimeline,
  deriveDetailStatus,
  deriveRecommendations,
  extractOcrMetadata,
  isSafeNotFoundError,
  severityBadgeClass,
  type LifecycleLabels,
  type TimelineStep,
} from "@/components/documents/detail/detail-lifecycle";
import type { DocumentDetailResponse } from "@/lib/api/documents";
import { normalizeApiError } from "@/lib/api/errors";

const labels: LifecycleLabels = {
  extract: "L-extract",
  detect_ocr: "L-detect",
  ocr: "L-ocr",
  chunk: "L-chunk",
  embed: "L-embed",
  index: "L-index",
  extract_entities: "L-entities",
  ready_for_chat: "L-ready",
  ready_for_chat_description: "L-ready-desc",
};

function detail(over: Record<string, unknown> = {}): DocumentDetailResponse {
  return {
    document_id: "doc-1",
    status: "processing",
    updated_at: "2026-01-01T00:00:00Z",
    lifecycle_timeline: [],
    ...over,
  } as unknown as DocumentDetailResponse;
}

function backendStep(over: Record<string, unknown> = {}) {
  return {
    step: "extract",
    label: "Raw",
    description: "desc",
    status: "completed",
    document_id: "doc-1",
    logs: [],
    ...over,
  };
}

function step(over: Partial<TimelineStep> = {}): TimelineStep {
  return {
    key: "k",
    label: "Label",
    description: "",
    state: "completed",
    timestamp: "ts",
    documentId: null,
    logs: [],
    pipelineRunId: null,
    pipelineType: null,
    durationMs: null,
    status: null,
    outputs: null,
    ...over,
  };
}

describe("buildLifecycleTimeline", () => {
  it("returns an empty list when the timeline is not an array", () => {
    expect(
      buildLifecycleTimeline(detail({ lifecycle_timeline: null }), labels),
    ).toEqual([]);
  });

  it("maps backend steps, normalizes labels and drops pending ones", () => {
    const result = buildLifecycleTimeline(
      detail({
        lifecycle_timeline: [
          backendStep({
            step: "extract",
            completed_at: "c",
            started_at: "s",
            logs: ["a"],
            pipeline_run_id: "run",
            pipeline_type: "ingest",
            duration_ms: 5,
            outputs: { x: 1 },
          }),
          backendStep({ step: "detect_ocr", status: "skipped" }),
          backendStep({ step: "ocr", status: "running", started_at: "s2" }),
          backendStep({ step: "chunk", status: "failed", logs: null }),
          backendStep({ step: "embed", status: "pending" }),
          backendStep({ step: "index", status: "completed" }),
          backendStep({ step: "custom", label: "Custom Label" }),
        ],
      }),
      labels,
    );
    expect(result.map((s) => s.key)).toEqual([
      "extract",
      "detect_ocr",
      "ocr",
      "chunk",
      "index",
      "custom",
    ]);
    expect(result.map((s) => s.label)).toEqual([
      "L-extract",
      "L-detect",
      "L-ocr",
      "L-chunk",
      "L-index",
      "Custom Label",
    ]);
    expect(result[0]).toMatchObject({
      state: "completed",
      timestamp: "c",
      logs: ["a"],
      pipelineRunId: "run",
      pipelineType: "ingest",
      durationMs: 5,
      outputs: { x: 1 },
    });
    expect(result[1].state).toBe("completed");
    expect(result[2]).toMatchObject({ state: "active", timestamp: "s2" });
    expect(result[3]).toMatchObject({ state: "failed", logs: [] });
    expect(result[4]).toMatchObject({
      timestamp: null,
      pipelineRunId: null,
      pipelineType: null,
      durationMs: null,
      outputs: null,
    });
  });

  it("normalizes the embed label", () => {
    const result = buildLifecycleTimeline(
      detail({ lifecycle_timeline: [backendStep({ step: "embed" })] }),
      labels,
    );
    expect(result[0].label).toBe("L-embed");
  });

  it.each([
    ["completed", "completed", "completed"],
    ["failed", "failed", "failed"],
    ["extracting", "active", "running"],
  ])("synthesizes a graph step for %s", (graphStatus, state, status) => {
    const result = buildLifecycleTimeline(
      detail({ graph_extraction_status: graphStatus }),
      labels,
    );
    expect(result).toHaveLength(1);
    expect(result[0]).toMatchObject({
      key: "extract_entities",
      label: "L-entities",
      state,
      status,
      documentId: "doc-1",
    });
  });

  it("does not synthesize graph step for pending, skipped, null or existing", () => {
    expect(
      buildLifecycleTimeline(
        detail({ graph_extraction_status: "pending" }),
        labels,
      ),
    ).toEqual([]);
    expect(
      buildLifecycleTimeline(
        detail({ graph_extraction_status: "skipped" }),
        labels,
      ),
    ).toEqual([]);
    expect(buildLifecycleTimeline(detail(), labels)).toEqual([]);
    const existing = buildLifecycleTimeline(
      detail({
        graph_extraction_status: "failed",
        lifecycle_timeline: [backendStep({ step: "extract_entities" })],
      }),
      labels,
    );
    expect(existing).toHaveLength(1);
    expect(existing[0].state).toBe("completed");
  });

  it("appends ready_for_chat for indexed documents once", () => {
    const result = buildLifecycleTimeline(
      detail({ status: "indexed" }),
      labels,
    );
    expect(result).toHaveLength(1);
    expect(result[0]).toMatchObject({
      key: "ready_for_chat",
      description: "L-ready-desc",
      timestamp: "2026-01-01T00:00:00Z",
    });
    const nullTs = buildLifecycleTimeline(
      detail({ status: "indexed", updated_at: undefined }),
      labels,
    );
    expect(nullTs[0].timestamp).toBeNull();
    const dup = buildLifecycleTimeline(
      detail({
        status: "indexed",
        lifecycle_timeline: [backendStep({ step: "ready_for_chat" })],
      }),
      labels,
    );
    expect(dup).toHaveLength(1);
    expect(dup[0].label).toBe("L-ready");
  });
});

describe("extractOcrMetadata", () => {
  it("returns null without a detect step", () => {
    expect(extractOcrMetadata([step({ key: "ocr" })])).toBeNull();
  });

  it("returns not_required defaults", () => {
    expect(
      extractOcrMetadata([step({ key: "detect_ocr", outputs: null })]),
    ).toMatchObject({
      required: false,
      mode: "text",
      status: "not_required",
      nativeTextPages: 0,
      languages: [],
    });
    expect(
      extractOcrMetadata([
        step({
          key: "detect_ocr",
          outputs: { requires_ocr: false, mode: "m", native_text_pages: 4 },
        }),
      ]),
    ).toMatchObject({ mode: "m", nativeTextPages: 4 });
  });

  it("returns full metadata when OCR is required", () => {
    const result = extractOcrMetadata([
      step({
        key: "detect_ocr",
        outputs: { requires_ocr: true, mode: "scan", native_text_pages: 2 },
      }),
      step({
        key: "ocr",
        outputs: {
          mode: "ocr-mode",
          status: "done",
          languages: ["en"],
          pages_processed: 3,
          pages_completed: 2,
          pages_failed: 1,
          duration_ms: 0,
          warnings: ["w"],
        },
      }),
    ]);
    expect(result).toEqual({
      required: true,
      mode: "ocr-mode",
      status: "done",
      languages: ["en"],
      pagesProcessed: 3,
      pagesCompleted: 2,
      pagesFailed: 1,
      nativeTextPages: 2,
      durationMs: 0,
      warnings: ["w"],
    });
  });

  it("falls back to defaults when the OCR step is missing", () => {
    expect(
      extractOcrMetadata([
        step({
          key: "detect_ocr",
          outputs: { requires_ocr: true, mode: "scan" },
        }),
      ]),
    ).toMatchObject({
      mode: "scan",
      status: "unknown",
      languages: [],
      durationMs: null,
      warnings: [],
    });
    expect(
      extractOcrMetadata([
        step({ key: "detect_ocr", outputs: { requires_ocr: true } }),
      ])?.mode,
    ).toBe("unknown");
  });
});

describe("deriveDetailStatus / isSafeNotFoundError / severity", () => {
  it("prefers live status", () => {
    expect(
      deriveDetailStatus(detail({ status: "processing" }), {
        status: "indexed",
      } as never),
    ).toBe("indexed");
    expect(
      deriveDetailStatus(detail({ status: "processing" }), undefined),
    ).toBe("processing");
  });

  it("only treats 403/404 API errors as safe not-found", () => {
    expect(isSafeNotFoundError(new Error("x"))).toBe(false);
    expect(
      isSafeNotFoundError(normalizeApiError({ status: 404, payload: {} })),
    ).toBe(true);
    expect(
      isSafeNotFoundError(normalizeApiError({ status: 403, payload: {} })),
    ).toBe(true);
    expect(
      isSafeNotFoundError(normalizeApiError({ status: 500, payload: {} })),
    ).toBe(false);
  });

  it("maps severity classes", () => {
    expect(severityBadgeClass("critical")).toContain("rose");
    expect(severityBadgeClass("warning")).toContain("amber");
  });
});

describe("buildErrorRows", () => {
  it("builds document and log rows", () => {
    const rows = buildErrorRows(
      detail({
        error_message: "bad",
        error_details: { stage: "chunk", message: "detail msg", code: "E1" },
      }),
      [
        step({
          key: "s1",
          label: "S1",
          state: "failed",
          logs: ["  plain  ", "   "],
        }),
        step({ key: "s2", label: "S2", logs: ["Fatal thing", "ok line"] }),
      ],
      "Processing",
    );
    expect(rows[0]).toMatchObject({
      key: "document-error",
      type: "chunk",
      message: "detail msg",
      code: "E1",
      severity: "critical",
    });
    expect(rows.slice(1).map((r) => [r.key, r.severity, r.message])).toEqual([
      ["s1-0", "critical", "plain"],
      ["s2-0", "critical", "Fatal thing"],
      ["s2-1", "warning", "ok line"],
    ]);
  });

  it("falls back to processing label and error_message", () => {
    const rows = buildErrorRows(
      detail({ error_message: "bad", error_details: null }),
      [],
      "Processing",
    );
    expect(rows[0]).toMatchObject({
      type: "Processing",
      message: "bad",
      code: null,
    });
    expect(buildErrorRows(detail(), [], "P")).toEqual([]);
  });
});

describe("deriveRecommendations", () => {
  const rec = {
    retryIndexing: "retry",
    openPipeline: "pipeline",
    smallerChunks: "smaller",
    noErrors: "none",
  };
  it("returns the no-errors message when nothing applies", () => {
    expect(
      deriveRecommendations(detail({ page_count: 5 }), [step()], rec),
    ).toEqual(["none"]);
  });
  it("collects all applicable recommendations", () => {
    expect(
      deriveRecommendations(
        detail({ error_details: { retryable: true }, page_count: 101 }),
        [step({ state: "failed" })],
        rec,
      ),
    ).toEqual(["retry", "pipeline", "smaller"]);
    expect(
      deriveRecommendations(detail(), [step({ logs: ["timeout hit"] })], rec),
    ).toEqual(["pipeline"]);
  });
});
