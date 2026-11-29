import { renderToString } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  canViewAdminUsage,
  canViewFeedbackReview,
  computeIndexingSuccess,
  extractAverageConfidence,
  extractAverageLatencyMs,
  extractLatencyScore,
  formatInteger,
  formatLatencyMs,
  formatPercentage,
  formatUsd,
  resolveUsageDateRange,
} from "@/lib/dashboard";
import {
  canForceReindexDocument,
  canReindexDocument,
  getDocumentLifecycleActionErrorMessage,
  isDeletionInProgress,
  isRetainedByPolicy,
} from "@/lib/documents-ui";
import { ApiClientError } from "@/lib/api/errors";
import { useHelpCenter, HelpCenterContext } from "@/lib/help-center-context";
import {
  applyServerReset,
  createDefaultOnboardingState,
  readOnboardingState,
  writeOnboardingState,
} from "@/lib/onboarding";
import { useFeatureFlags } from "@/lib/use-feature-flags";
import { useAuthSession } from "@/lib/use-auth-session";
import { clearSessionStorage, writeSessionToStorage } from "@/lib/auth-session";
import { clearCrossTabRefreshLease } from "@/lib/auth-refresh-coordinator";
import { createDefaultConsentDecisions } from "@/lib/consent";

const flagsApi = vi.hoisted(() => ({ getPublicFeatureFlags: vi.fn() }));
vi.mock("@/lib/api/feature-flags", () => flagsApi);

function usage(totals: Record<string, unknown>, series: unknown[] = []) {
  return { totals, series } as never;
}

describe("dashboard helpers", () => {
  it("falls back to the 30 day range for an unknown preset", () => {
    const now = new Date("2026-03-10T15:00:00Z");
    expect(resolveUsageDateRange("7d", now)).toEqual({
      from: "2026-03-04",
      to: "2026-03-10",
    });
    expect(resolveUsageDateRange("bogus" as never, now)).toEqual({
      from: "2026-02-09",
      to: "2026-03-10",
    });
  });

  it("gates usage and feedback views by role", () => {
    expect(canViewAdminUsage("owner")).toBe(true);
    expect(canViewAdminUsage("member")).toBe(false);
    expect(canViewAdminUsage(null)).toBe(false);
    expect(canViewFeedbackReview("reviewer")).toBe(true);
    expect(canViewFeedbackReview("admin")).toBe(true);
    expect(canViewFeedbackReview("viewer")).toBe(false);
    expect(canViewFeedbackReview(undefined)).toBe(false);
  });

  it("formats missing and negative numbers safely", () => {
    expect(formatInteger(null)).toBe("N/A");
    expect(formatInteger(Number.NaN)).toBe("N/A");
    expect(formatInteger(1234)).toBe("1,234");
    expect(formatPercentage(undefined)).toBe("N/A");
    expect(formatPercentage(2)).toBe("100.0%");
    expect(formatLatencyMs(undefined)).toBe("N/A");
    expect(formatLatencyMs(-3)).toBe("0 ms");
    expect(formatUsd(-5)).toBe("$0.00");
    expect(formatUsd(1.234)).toBe("$1.23");
    expect(formatUsd(null)).toBe("N/A");
  });

  it("computes indexing success only for sane inputs", () => {
    expect(computeIndexingSuccess(0, 0)).toBeNull();
    expect(computeIndexingSuccess(Number.NaN, 1)).toBeNull();
    expect(computeIndexingSuccess(10, -1)).toBeNull();
    expect(computeIndexingSuccess(10, Number.POSITIVE_INFINITY)).toBeNull();
    expect(computeIndexingSuccess(10, 5)).toBe(0.5);
    expect(computeIndexingSuccess(10, 50)).toBe(1);
  });

  it("extracts confidence from totals, then from the series average", () => {
    expect(extractAverageConfidence(usage({ avg_confidence: 0.7 }))).toBe(0.7);
    expect(
      extractAverageConfidence(
        usage({}, [
          { confidence_avg: 0.5 },
          { average_confidence: 0.9 },
          { other: 1 },
        ]),
      ),
    ).toBeCloseTo(0.7);
    expect(extractAverageConfidence(usage({}, [{}]))).toBeNull();
    expect(extractAverageConfidence(usage({ avg_confidence: "x" }))).toBeNull();
  });

  it("extracts latency from totals, then from the series average", () => {
    expect(extractAverageLatencyMs(usage({ latency_ms_avg: 120 }))).toBe(120);
    expect(
      extractAverageLatencyMs(
        usage({}, [{ avg_latency_ms: 100 }, { answer_latency_ms_avg: 300 }]),
      ),
    ).toBe(200);
    expect(extractAverageLatencyMs(usage({}, []))).toBeNull();
  });

  it("derives and clamps the latency score", () => {
    expect(extractLatencyScore(usage({ latency_score: 150 }))).toBe(100);
    expect(extractLatencyScore(usage({ avg_latency_score: -4 }))).toBe(0);
    expect(
      extractLatencyScore(
        usage({}, [{ latency_score: 60 }, { avg_latency_score: 80 }]),
      ),
    ).toBe(70);
    expect(extractLatencyScore(usage({ avg_latency_ms: 600 }))).toBe(50);
    expect(extractLatencyScore(usage({ avg_latency_ms: 5000 }))).toBe(0);
    expect(extractLatencyScore(usage({}))).toBeNull();
  });
});

describe("documents-ui lifecycle helpers", () => {
  function conflict() {
    return new ApiClientError({
      status: 409,
      code: "conflict",
      message: "m",
      details: null,
      requestId: null,
      userMessage: "Conflict happened.",
      actionMessage: "",
      retryable: false,
    });
  }

  it("maps status to reindex/force/deletion/retention capabilities", () => {
    expect(canReindexDocument("uploaded")).toBe(true);
    expect(canReindexDocument("indexed")).toBe(true);
    expect(canReindexDocument("failed")).toBe(true);
    expect(canReindexDocument("processing")).toBe(false);
    expect(canForceReindexDocument("processing")).toBe(true);
    expect(canForceReindexDocument("indexed")).toBe(false);
    expect(isDeletionInProgress("delete_requested")).toBe(true);
    expect(isDeletionInProgress("deleting")).toBe(true);
    expect(isDeletionInProgress("indexed")).toBe(false);
    expect(isRetainedByPolicy("retained_by_policy")).toBe(true);
    expect(isRetainedByPolicy("indexed")).toBe(false);
  });

  it("explains 409 conflicts per action and defers to the API otherwise", () => {
    expect(
      getDocumentLifecycleActionErrorMessage("delete", conflict()),
    ).toMatch(/cannot be deleted/);
    expect(
      getDocumentLifecycleActionErrorMessage("reindex", conflict()),
    ).toMatch(/cannot be re-indexed/);
    expect(
      getDocumentLifecycleActionErrorMessage("delete", new Error("boom")),
    ).toBe("boom");
  });
});

describe("onboarding state storage", () => {
  beforeEach(() => window.localStorage.clear());
  afterEach(() => vi.restoreAllMocks());

  it("returns the state unchanged unless a newer server reset arrives", () => {
    const state = createDefaultOnboardingState();
    expect(applyServerReset(state, null)).toBe(state);
    const acked = { ...state, dismissed: true, acknowledgedResetAt: "t1" };
    expect(applyServerReset(acked, "t1")).toBe(acked);
    expect(applyServerReset(acked, "t2")).toEqual({
      ...createDefaultOnboardingState(),
      acknowledgedResetAt: "t2",
    });
  });

  it("migrates legacy stored state without acknowledgedResetAt", () => {
    window.localStorage.setItem(
      "rudix.onboarding.v1.u1",
      JSON.stringify({
        version: 1,
        dismissed: true,
        manuallyCompleted: ["upload_document"],
        tourSeen: true,
      }),
    );
    expect(readOnboardingState("u1")).toEqual({
      version: 1,
      dismissed: true,
      manuallyCompleted: ["upload_document"],
      tourSeen: true,
      acknowledgedResetAt: null,
    });
  });

  it("keeps stored acknowledgedResetAt and rejects malformed data", () => {
    const stored = {
      ...createDefaultOnboardingState(),
      acknowledgedResetAt: "x",
    };
    writeOnboardingState("u2", stored);
    expect(readOnboardingState("u2")).toEqual(stored);
    window.localStorage.setItem("rudix.onboarding.v1.u3", "null");
    expect(readOnboardingState("u3")).toEqual(createDefaultOnboardingState());
    window.localStorage.setItem("rudix.onboarding.v1.u4", "{bad");
    expect(readOnboardingState("u4")).toEqual(createDefaultOnboardingState());
    expect(readOnboardingState("missing")).toEqual(
      createDefaultOnboardingState(),
    );
  });

  it("tolerates storage write failures and a missing window", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("quota");
    });
    expect(() =>
      writeOnboardingState("u", createDefaultOnboardingState()),
    ).not.toThrow();
    vi.stubGlobal("window", undefined);
    try {
      expect(readOnboardingState("u")).toEqual(createDefaultOnboardingState());
      expect(() =>
        writeOnboardingState("u", createDefaultOnboardingState()),
      ).not.toThrow();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("help center context", () => {
  it("returns inert handlers outside a provider", () => {
    const { result } = renderHook(() => useHelpCenter());
    expect(result.current.openHelpCenter("billing")).toBeUndefined();
    expect(result.current.openKeyboardShortcuts()).toBeUndefined();
  });

  it("returns the provided value inside a provider", () => {
    const value = { openHelpCenter: vi.fn(), openKeyboardShortcuts: vi.fn() };
    const { result } = renderHook(() => useHelpCenter(), {
      wrapper: ({ children }) => (
        <HelpCenterContext.Provider value={value}>
          {children}
        </HelpCenterContext.Provider>
      ),
    });
    expect(result.current).toBe(value);
  });
});

describe("useFeatureFlags", () => {
  function wrapper({ children }: { children: React.ReactNode }) {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    return (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
  }

  it("is empty and not enabled before data arrives, then reflects flags", async () => {
    flagsApi.getPublicFeatureFlags.mockResolvedValue({
      flags: { agents: true, graph: false },
    });
    const { result } = renderHook(() => useFeatureFlags(), { wrapper });
    expect(result.current.isLoading).toBe(true);
    expect(result.current.flags).toEqual({});
    expect(result.current.isEnabled("agents" as never)).toBe(false);
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.isEnabled("agents" as never)).toBe(true);
    expect(result.current.isEnabled("graph" as never)).toBe(false);
    expect(result.current.isError).toBe(false);
  });

  it("reports errors", async () => {
    flagsApi.getPublicFeatureFlags.mockRejectedValue(new Error("down"));
    const { result } = renderHook(() => useFeatureFlags(), { wrapper });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.flags).toEqual({});
  });
});

describe("useAuthSession on the server", () => {
  it("renders the loading state with no session during SSR", () => {
    let status = "";
    function Probe() {
      status = useAuthSession().state.status;
      return null;
    }
    renderToString(<Probe />);
    expect(status).toBe("loading");
  });
});

describe("consent defaults", () => {
  it("opts in to functional storage only", () => {
    expect(createDefaultConsentDecisions()).toEqual({
      functional: true,
      analytics: false,
    });
  });
});
