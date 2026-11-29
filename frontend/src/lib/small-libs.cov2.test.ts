import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { announce } from "@/lib/a11y";
import { ApiClientError } from "@/lib/api/errors";
import {
  clearConsentRecord,
  CONSENT_POLICY_VERSION,
  hasCurrentConsent,
  readConsentRecord,
  writeConsentRecord,
} from "@/lib/consent";
import {
  extractRequestIdFromError,
  getSupportAction,
  isEndpointNotFoundError,
  isForbiddenError,
} from "@/lib/forbidden";
import {
  buildPipelineExplorerHref,
  normalizePipelineRunType,
  parsePipelineExplorerQuery,
} from "@/lib/pipeline-links";

function apiError(status: number, requestId: string | null = null) {
  return new ApiClientError({
    status,
    code: "x",
    message: "m",
    details: null,
    requestId,
    userMessage: "u",
    actionMessage: "a",
    retryable: false,
  });
}

describe("a11y announce", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    vi.restoreAllMocks();
  });

  it("writes to the polite region after clearing it", () => {
    document.body.innerHTML =
      '<div id="a11y-announcer">old</div><div id="a11y-announcer-assertive"></div>';
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      cb(0);
      return 1;
    });
    announce("Saved");
    expect(document.getElementById("a11y-announcer")?.textContent).toBe(
      "Saved",
    );
    expect(
      document.getElementById("a11y-announcer-assertive")?.textContent,
    ).toBe("");
  });

  it("targets the assertive region and clears before the frame fires", () => {
    document.body.innerHTML = '<div id="a11y-announcer-assertive">old</div>';
    let frame: FrameRequestCallback | null = null;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      frame = cb;
      return 1;
    });
    announce("Boom", "assertive");
    const region = document.getElementById("a11y-announcer-assertive")!;
    expect(region.textContent).toBe("");
    frame!(0);
    expect(region.textContent).toBe("Boom");
  });

  it("does nothing when the region is missing", () => {
    const raf = vi.spyOn(window, "requestAnimationFrame");
    announce("nobody listens");
    expect(raf).not.toHaveBeenCalled();
  });
});

describe("consent storage", () => {
  const record = {
    policyVersion: CONSENT_POLICY_VERSION,
    timestamp: 1,
    decisions: { functional: true, analytics: true },
  };

  beforeEach(() => window.localStorage.clear());
  afterEach(() => vi.restoreAllMocks());

  it.each([
    ["not an object", "5"],
    ["null", "null"],
    ["missing policyVersion", JSON.stringify({ ...record, policyVersion: 1 })],
    ["bad timestamp", JSON.stringify({ ...record, timestamp: "x" })],
    ["null decisions", JSON.stringify({ ...record, decisions: null })],
    [
      "bad decision flags",
      JSON.stringify({ ...record, decisions: { functional: 1, analytics: 1 } }),
    ],
    ["invalid json", "{oops"],
  ])("rejects a stored record that is %s", (_name, raw) => {
    window.localStorage.setItem("rudix.consent.v1", raw);
    expect(readConsentRecord()).toBeNull();
    expect(hasCurrentConsent()).toBe(false);
  });

  it("round-trips a valid record and detects a stale policy version", () => {
    writeConsentRecord(record);
    expect(readConsentRecord()).toEqual(record);
    expect(hasCurrentConsent()).toBe(true);
    writeConsentRecord({ ...record, policyVersion: "0.1" });
    expect(hasCurrentConsent()).toBe(false);
    clearConsentRecord();
    expect(readConsentRecord()).toBeNull();
  });

  it("swallows storage errors on write, clear and read", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("quota");
    });
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
      throw new Error("denied");
    });
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("denied");
    });
    expect(() => writeConsentRecord(record)).not.toThrow();
    expect(() => clearConsentRecord()).not.toThrow();
    expect(readConsentRecord()).toBeNull();
  });

  it("is inert without a window", () => {
    vi.stubGlobal("window", undefined);
    try {
      expect(readConsentRecord()).toBeNull();
      expect(() => writeConsentRecord(record)).not.toThrow();
      expect(() => clearConsentRecord()).not.toThrow();
    } finally {
      vi.unstubAllGlobals();
    }
    expect(window.localStorage.getItem("rudix.consent.v1")).toBeNull();
  });
});

describe("forbidden helpers", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("classifies 404 and 410 as endpoint-not-found", () => {
    expect(isEndpointNotFoundError(apiError(404))).toBe(true);
    expect(isEndpointNotFoundError(apiError(410))).toBe(true);
    expect(isEndpointNotFoundError(apiError(500))).toBe(false);
    expect(isEndpointNotFoundError({ status: 404 })).toBe(true);
    expect(isEndpointNotFoundError({ status: 410 })).toBe(true);
    expect(isEndpointNotFoundError({ status: 200 })).toBe(false);
    expect(isEndpointNotFoundError("nope")).toBe(false);
    expect(isEndpointNotFoundError(null)).toBe(false);
  });

  it("detects forbidden from plain status objects", () => {
    expect(isForbiddenError({ status: 403 })).toBe(true);
    expect(isForbiddenError({ status: 401 })).toBe(false);
    expect(isForbiddenError(apiError(500))).toBe(false);
    expect(isForbiddenError(undefined)).toBe(false);
  });

  it("extracts sanitized request ids from several error shapes", () => {
    expect(extractRequestIdFromError(apiError(403, "req-1"))).toBe("req-1");
    expect(extractRequestIdFromError(apiError(403, "bad id!"))).toBeNull();
    expect(extractRequestIdFromError({ requestId: "r-2" })).toBe("r-2");
    expect(extractRequestIdFromError({ request_id: "r-3" })).toBe("r-3");
    expect(extractRequestIdFromError({})).toBeNull();
    expect(extractRequestIdFromError("str")).toBeNull();
    expect(extractRequestIdFromError(null)).toBeNull();
  });

  it("prefers the support URL, then the email, then nothing", () => {
    vi.stubEnv("NEXT_PUBLIC_SUPPORT_URL", " https://help.example.com ");
    vi.stubEnv("NEXT_PUBLIC_SUPPORT_EMAIL", "a@example.com");
    expect(getSupportAction()).toEqual({
      href: "https://help.example.com",
      label: "Contact support",
    });
    vi.stubEnv("NEXT_PUBLIC_SUPPORT_URL", "   ");
    expect(getSupportAction()).toEqual({
      href: "mailto:a@example.com",
      label: "Email support",
    });
    vi.stubEnv("NEXT_PUBLIC_SUPPORT_URL", "");
    vi.stubEnv("NEXT_PUBLIC_SUPPORT_EMAIL", "");
    expect(getSupportAction()).toBeNull();
  });
});

describe("pipeline links", () => {
  it("normalizes run types", () => {
    expect(normalizePipelineRunType(" chat.answer ")).toBe("chat.answer");
    expect(normalizePipelineRunType("bogus")).toBeNull();
    expect(normalizePipelineRunType("  ")).toBeNull();
    expect(normalizePipelineRunType(null)).toBeNull();
  });

  it("builds hrefs with every supported param", () => {
    const href = buildPipelineExplorerHref({
      runId: " r1 ",
      runType: "document.process",
      documentId: "d1",
      chatMessageId: "m1",
      evaluationRunId: "e1",
    });
    const url = new URL(href, "http://x");
    expect(url.pathname).toBe("/rag-pipeline");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      run_id: "r1",
      run_type: "document.process",
      document_id: "d1",
      chat_message_id: "m1",
      evaluation_run_id: "e1",
    });
  });

  it("returns the bare path when nothing usable is given", () => {
    expect(buildPipelineExplorerHref({ runType: "bogus", runId: " " })).toBe(
      "/rag-pipeline",
    );
  });

  it("parses the query with fallbacks to pipeline_* names", () => {
    const parsed = parsePipelineExplorerQuery(
      new URLSearchParams("pipeline_run_id=r9&pipeline_type=evaluation.run"),
    );
    expect(parsed).toEqual({
      runId: "r9",
      runType: "evaluation.run",
      documentId: null,
      chatMessageId: null,
      evaluationRunId: null,
      hasContext: true,
    });
    expect(parsePipelineExplorerQuery(new URLSearchParams("")).hasContext).toBe(
      false,
    );
  });
});
