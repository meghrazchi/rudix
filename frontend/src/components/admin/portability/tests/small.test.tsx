import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  PortabilityErrorAlert,
  jobFailureKey,
  stageKey,
  portabilityErrorKey,
} from "@/components/admin/portability/errors";
import {
  formatByteCount,
  formatDateTime,
} from "@/components/admin/portability/download";
import {
  importStep,
  isOpenImport,
} from "@/components/admin/portability/importStep";
import {
  apiError,
  makeJob,
} from "@/components/admin/portability/tests/helpers";
import { ProgressBar } from "@/components/admin/portability/ProgressBar";
import { isActiveJob } from "@/components/admin/portability/useOrgJobs";

describe("portabilityErrorKey", () => {
  it.each([
    [apiError(429, "x"), "rateLimited"],
    [apiError(409, "upload_closed"), "upload_closed"],
    [apiError(403, "other"), "forbidden"],
    [apiError(404, "other"), "notFound"],
    [apiError(503, "other"), "queue_unavailable"],
    [apiError(500, "other"), "generic"],
    [apiError(401, "other"), "unauthorized"],
    [apiError(409, "other"), "conflict"],
    [apiError(410, "other"), "archive_expired"],
    [apiError(416, "other"), "rangeInvalid"],
    [new Error("x"), "generic"],
  ])("maps %#", (error, key) => {
    expect(portabilityErrorKey(error)).toBe(key);
  });

  it("renders the message without a request id when there is none", () => {
    render(<PortabilityErrorAlert error={new Error("x")} />);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Something went wrong. Try again.",
    );
    expect(screen.queryByText(/Request ID/)).not.toBeInTheDocument();
  });
});

describe("job failure and stage keys", () => {
  it("never uses server text", () => {
    expect(jobFailureKey("archive_expired")).toBe("archive_expired");
    expect(jobFailureKey("Disk /var/x failed")).toBe("jobFailed");
    expect(jobFailureKey(null)).toBe("jobFailed");
    expect(stageKey("tables")).toBe("tables");
    expect(stageKey("<b>")).toBeNull();
  });
});

describe("helpers", () => {
  it("formats bytes and dates", () => {
    expect(formatByteCount(5)).toBe("5 B");
    expect(formatByteCount(2048)).toBe("2.0 KB");
    expect(formatByteCount(3 * 1024 ** 2)).toBe("3.0 MB");
    expect(formatByteCount(5 * 1024 ** 3)).toBe("5.00 GB");
    expect(formatDateTime(null, "n/a")).toBe("n/a");
    expect(formatDateTime("garbage", "n/a")).toBe("garbage");
    expect(formatDateTime("2026-12-01T10:00:00Z", "n/a")).not.toBe("n/a");
  });

  it("derives wizard steps", () => {
    const step = (status: string, stage: string | null, parameters = {}) =>
      importStep(makeJob({ status, stage, parameters }));
    expect(step("completed", "completed")).toBe("done");
    expect(step("validated", "planned")).toBe("report");
    expect(step("validation_failed", "failed")).toBe("report");
    expect(step("queued", "upload")).toBe("upload");
    expect(step("queued", "x")).toBe("validating");
    expect(step("running", "x", { apply: {} })).toBe("applying");
    expect(step("failed", "rolled_back")).toBe("failed");
    expect(
      isOpenImport(makeJob({ job_type: "import", status: "validated" })),
    ).toBe(true);
    expect(
      isOpenImport(makeJob({ job_type: "import", status: "failed" })),
    ).toBe(false);
    expect(isOpenImport(makeJob({ job_type: "export" }))).toBe(false);
  });

  it("knows active jobs and draws progress", () => {
    expect(isActiveJob(undefined)).toBe(false);
    expect(isActiveJob(makeJob({ status: "queued" }))).toBe(true);
    expect(isActiveJob(makeJob({ status: "completed" }))).toBe(false);
    const { rerender } = render(<ProgressBar value={5} max={0} label="p" />);
    expect(screen.getByRole("progressbar")).toHaveAttribute(
      "aria-valuenow",
      "0",
    );
    rerender(<ProgressBar value={50} max={10} label="p" />);
    expect(screen.getByRole("progressbar")).toHaveAttribute(
      "aria-valuenow",
      "100",
    );
  });
});
