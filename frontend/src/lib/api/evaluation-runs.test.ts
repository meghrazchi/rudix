import { beforeEach, describe, expect, it, vi } from "vitest";

import * as runs from "./evaluation-runs";

const request = vi.hoisted(() => ({
  apiRequest: vi.fn(),
  apiRequestVoid: vi.fn(),
}));

vi.mock("@/lib/api/request", () => request);

beforeEach(() => {
  vi.clearAllMocks();
  request.apiRequest.mockResolvedValue({});
});

describe("evaluation run client", () => {
  it("calls the run routes with encoded ids", async () => {
    const calls: [() => unknown, string][] = [
      [() => runs.listRuns(), "/evaluations/runs"],
      [() => runs.getRun("a/b"), "/evaluations/runs/a%2Fb"],
      [() => runs.dryRun("s", {}), "/evaluations/run"],
      [() => runs.startRun("s", {}, "key"), "/evaluations/run"],
      [() => runs.runAction("r", "cancel"), "/evaluations/runs/r/cancel"],
      [() => runs.exportRun("r", "csv"), "/evaluations/runs/r/export"],
      [() => runs.listRunItems("r", {}), "/evaluations/runs/r/items"],
      [
        () => runs.reviewItem("r", "i", { metric: "m", score: 1, reason: "x" }),
        "/evaluations/runs/r/items/i/review",
      ],
      [() => runs.getComparison("r", "o"), "/evaluations/runs/r/comparison"],
      [
        () => runs.listChangedItems("r", {}),
        "/evaluations/runs/r/comparison/items",
      ],
      [() => runs.getReferenceRun("s"), "/evaluation-sets/s/reference-run"],
      [
        () => runs.setReferenceRun("s", null),
        "/evaluation-sets/s/reference-run",
      ],
      [() => runs.getCalibration(), "/evaluations/calibration"],
      [
        () => runs.listCalibrationExamples(),
        "/evaluations/calibration/examples",
      ],
      [
        () => runs.addCalibrationExample({} as never),
        "/evaluations/calibration/examples",
      ],
      [() => runs.startCalibration(), "/evaluations/calibration/run"],
      [() => runs.listSchedules(), "/evaluations/schedules"],
      [() => runs.createSchedule({} as never), "/evaluations/schedules"],
      [() => runs.updateSchedule("x", {}), "/evaluations/schedules/x"],
    ];
    for (const [call, path] of calls) {
      await call();
      expect(request.apiRequest.mock.calls.at(-1)?.[0]).toBe(path);
    }
    await runs.deleteCalibrationExample("e");
    expect(request.apiRequestVoid).toHaveBeenLastCalledWith(
      "/evaluations/calibration/examples/e",
      { method: "DELETE" },
    );
    await runs.deleteSchedule("x");
    expect(request.apiRequestVoid).toHaveBeenLastCalledWith(
      "/evaluations/schedules/x",
      { method: "DELETE" },
    );
  });

  it("sends the idempotency key of a start", async () => {
    await runs.startRun("s", { trials: 2 }, "key-1");
    expect(request.apiRequest).toHaveBeenCalledWith("/evaluations/run", {
      method: "POST",
      headers: { "Idempotency-Key": "key-1" },
      json: { evaluation_set_id: "s", config: { trials: 2 } },
    });
  });
});
