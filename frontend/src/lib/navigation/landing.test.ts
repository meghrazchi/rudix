import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const getMyPreferences = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/profile", () => ({ getMyPreferences }));

import type { AuthenticatedSession } from "@/lib/auth-session";
import { resolveSignedInTarget } from "@/lib/navigation/landing";

const SESSION: AuthenticatedSession = {
  userId: "u1",
  email: "u@x.test",
  role: "member",
  organizationId: "org-1",
  organizationName: "Org",
  accessToken: "tok",
};

beforeEach(() => {
  getMyPreferences.mockReset();
});
afterEach(() => {
  vi.useRealTimers();
});

describe("resolveSignedInTarget", () => {
  it("goes to the page that was asked for without reading preferences", async () => {
    await expect(resolveSignedInTarget("/reports?a=1", SESSION)).resolves.toBe(
      "/reports?a=1",
    );
    expect(getMyPreferences).not.toHaveBeenCalled();
  });

  it.each([null, "", "/dashboard"])(
    "uses the chosen first page for next=%j",
    async (next) => {
      getMyPreferences.mockResolvedValue({ landingPage: "/documents" });
      await expect(resolveSignedInTarget(next, SESSION)).resolves.toBe(
        "/documents",
      );
    },
  );

  it("starts on chat without a choice or when reading it fails", async () => {
    getMyPreferences.mockResolvedValue({});
    await expect(resolveSignedInTarget(null, SESSION)).resolves.toBe("/chat");
    getMyPreferences.mockRejectedValue(new Error("offline"));
    await expect(resolveSignedInTarget(null, SESSION)).resolves.toBe("/chat");
  });

  it("does not wait longer than two seconds", async () => {
    vi.useFakeTimers();
    getMyPreferences.mockReturnValue(new Promise(() => undefined));
    const target = resolveSignedInTarget(null, SESSION);
    await vi.advanceTimersByTimeAsync(2_000);
    await expect(target).resolves.toBe("/chat");
  });
});
