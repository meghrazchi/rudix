import { renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  addFrontendBreadcrumb: vi.fn(),
  captureFrontendException: vi.fn(),
}));

vi.mock("@/lib/observability", () => mocks);

import { useReportRouteError } from "@/components/errors/useReportRouteError";

beforeEach(() => {
  mocks.addFrontendBreadcrumb.mockReset();
  mocks.captureFrontendException.mockReset();
});

describe("useReportRouteError", () => {
  it("reports the error digest and route", () => {
    window.history.replaceState(null, "", "/documents");
    const error = Object.assign(new Error("boom"), { digest: "d-1" });
    renderHook(() => useReportRouteError(error));
    expect(mocks.addFrontendBreadcrumb).toHaveBeenCalledWith({
      category: "route.error",
      message: "Route-level rendering error captured",
      level: "error",
      data: { route: "/documents", digest: "d-1" },
    });
    expect(mocks.captureFrontendException).toHaveBeenCalledWith(error, {
      feature: "route.render",
      route: "/documents",
      level: "error",
      tags: { error_digest: "d-1" },
      extra: { error_name: "Error", error_message: "boom" },
    });
  });

  it("uses fallback values when the error has no digest", () => {
    window.history.replaceState(null, "", "/");
    const error = new Error("plain");
    renderHook(() => useReportRouteError(error));
    expect(mocks.addFrontendBreadcrumb.mock.calls[0][0].data.digest).toBeNull();
    expect(mocks.captureFrontendException.mock.calls[0][1].tags).toEqual({
      error_digest: "unknown",
    });
  });
});
