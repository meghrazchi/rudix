import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const legacy = vi.hoisted(() => ({
  pushFrontendBreadcrumb: vi.fn(),
  captureFrontendException: vi.fn(),
  isFrontendMonitoringEnabled: vi.fn(() => true),
  resetFrontendBreadcrumbsForTesting: vi.fn(),
}));

vi.mock("@/lib/observability/sentry", () => legacy);

import {
  addFrontendBreadcrumb,
  resetFrontendBreadcrumbsForTesting,
} from "@/lib/observability";

const originalDsn = process.env.NEXT_PUBLIC_SENTRY_DSN;
const originalClient = process.env.NEXT_PUBLIC_SENTRY_CLIENT;

beforeEach(() => {
  vi.clearAllMocks();
  process.env.NEXT_PUBLIC_SENTRY_DSN = "https://k@sentry.test/1";
  process.env.NEXT_PUBLIC_SENTRY_CLIENT = "legacy";
  resetFrontendBreadcrumbsForTesting();
});

afterEach(() => {
  if (originalDsn === undefined) delete process.env.NEXT_PUBLIC_SENTRY_DSN;
  else process.env.NEXT_PUBLIC_SENTRY_DSN = originalDsn;
  if (originalClient === undefined)
    delete process.env.NEXT_PUBLIC_SENTRY_CLIENT;
  else process.env.NEXT_PUBLIC_SENTRY_CLIENT = originalClient;
  resetFrontendBreadcrumbsForTesting();
});

describe("addFrontendBreadcrumb queue", () => {
  it("forwards the newest 50 queued breadcrumbs to the loaded backend", async () => {
    for (let i = 0; i < 55; i += 1) {
      addFrontendBreadcrumb({ category: "c", message: `m${i}` });
    }
    await vi.waitFor(() => {
      expect(legacy.pushFrontendBreadcrumb).toHaveBeenCalled();
    });
    const messages = legacy.pushFrontendBreadcrumb.mock.calls.map(
      (call) => (call[0] as { message: string }).message,
    );
    expect(messages).toHaveLength(50);
    expect(messages[0]).toBe("m5");
    expect(messages.at(-1)).toBe("m54");
  });

  it("keeps an explicit breadcrumb timestamp", async () => {
    addFrontendBreadcrumb({ category: "c", message: "m", timestamp: 1234 });
    await vi.waitFor(() => {
      expect(legacy.pushFrontendBreadcrumb).toHaveBeenCalledWith(
        expect.objectContaining({ message: "m", timestamp: 1234 }),
      );
    });
  });
});
