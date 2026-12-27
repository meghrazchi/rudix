import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { protectKeys } from "@/lib/api/protect-keys";
import { queryKeys } from "@/lib/api/query";
import {
  RealtimeInvalidator,
  RESYNC_KEYS,
  keysForEvent,
} from "@/lib/realtime/invalidation";
import type { RealtimeEvent } from "@/lib/realtime/types";

describe("RealtimeInvalidator flush edge cases", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("flushes without a scheduled timer and invalidates nothing when idle", () => {
    const queryClient = new QueryClient();
    const spy = vi.spyOn(queryClient, "invalidateQueries");
    const invalidator = new RealtimeInvalidator(queryClient);
    invalidator.flush();
    expect(spy).not.toHaveBeenCalled();
  });

  it("flushes pending keys early, cancelling the batch timer", () => {
    const queryClient = new QueryClient();
    const spy = vi.spyOn(queryClient, "invalidateQueries");
    const invalidator = new RealtimeInvalidator(queryClient);
    invalidator.handle({
      type: "documents.changed",
      payload: {},
    } as unknown as RealtimeEvent);
    invalidator.flush();
    expect(spy).toHaveBeenCalledWith({ queryKey: queryKeys.documents.all });
    spy.mockClear();
    vi.runAllTimers();
    expect(spy).not.toHaveBeenCalled();
  });

  it("refreshes the issue list, but never the open issue, on an AI security event", () => {
    const keys = keysForEvent({
      type: "ai_security.issue",
      payload: { issue_id: "i1", status: "open" },
    } as unknown as RealtimeEvent);
    expect(keys).toEqual([protectKeys.issueLists]);
    expect(protectKeys.issue("i1")[1]).not.toBe(keys[0][1]);
    expect(RESYNC_KEYS).toContainEqual(protectKeys.issueLists);
  });

  it("refreshes results and automations when a run ended", () => {
    const keys = keysForEvent({
      type: "automation.result",
      payload: { automation_id: "a1", run_id: "r1", status: "finished" },
    } as unknown as RealtimeEvent);
    expect(keys).toEqual([["automations"]]);
    expect(RESYNC_KEYS).toContainEqual(["automations"]);
  });

  it("dedupes resync keys and ignores events of unknown type", () => {
    const queryClient = new QueryClient();
    const spy = vi.spyOn(queryClient, "invalidateQueries");
    const invalidator = new RealtimeInvalidator(queryClient);
    expect(
      keysForEvent({
        type: "mystery",
        payload: {},
      } as unknown as RealtimeEvent),
    ).toEqual([]);
    invalidator.resync();
    invalidator.resync();
    invalidator.flush();
    expect(spy).toHaveBeenCalledTimes(RESYNC_KEYS.length);
  });
});

describe("evaluation run events", () => {
  it("invalidates the run and the run list", () => {
    expect(
      keysForEvent({
        type: "evaluation.run",
        payload: { run_id: "r1", status: "running" },
      } as RealtimeEvent),
    ).toEqual([queryKeys.evaluations.run("r1"), queryKeys.evaluations.runs()]);
  });
});
