// @vitest-environment node
import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  addFrontendBreadcrumb: vi.fn(),
  captureFrontendException: vi.fn(),
}));

vi.mock("@/lib/observability", () => mocks);

// There is no renderer without a DOM, so the effect runs as soon as it is
// registered.
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useEffect: (effect: () => void) => effect(),
}));

import { useReportRouteError } from "@/components/errors/useReportRouteError";

describe("useReportRouteError without a window", () => {
  it("reports the error without a route", () => {
    const error = new Error("boom");

    useReportRouteError(error);

    expect(mocks.addFrontendBreadcrumb).toHaveBeenCalledWith(
      expect.objectContaining({ data: { route: null, digest: null } }),
    );
    expect(mocks.captureFrontendException).toHaveBeenCalledWith(
      error,
      expect.objectContaining({
        route: undefined,
        tags: { error_digest: "unknown" },
      }),
    );
  });
});
