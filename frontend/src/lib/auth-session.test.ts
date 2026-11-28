import { afterEach, describe, expect, it } from "vitest";

import {
  AUTH_BOUNDARY_STORAGE_KEY,
  type AuthBoundaryEventDetail,
  type AuthBoundaryReason,
  emitAuthBoundaryEvent,
  getAuthBoundaryMessageKey,
  subscribeAuthBoundaryEvents,
  toKnownAuthBoundaryReason,
} from "@/lib/auth-session";

const KNOWN_REASONS: AuthBoundaryReason[] = [
  "signed_out",
  "session_expired",
  "session_revoked",
  "session_invalid",
  "session_refresh_failed",
];

function storedBoundary(): Record<string, unknown> {
  const raw = window.localStorage.getItem(AUTH_BOUNDARY_STORAGE_KEY);
  expect(raw).not.toBeNull();
  return JSON.parse(raw as string) as Record<string, unknown>;
}

describe("auth boundary storage", () => {
  afterEach(() => {
    window.localStorage.clear();
  });

  it("keeps every known reason literal", () => {
    for (const reason of KNOWN_REASONS) {
      expect(toKnownAuthBoundaryReason(reason)).toBe(reason);
    }
  });

  it("maps unknown and free-form values to a generic literal", () => {
    for (const value of [
      "eyJhbGciOiJIUzI1NiJ9.secret.token",
      "Refresh failed: upstream said no",
      "",
      null,
      undefined,
      42,
      { reason: "session_expired" },
    ]) {
      expect(toKnownAuthBoundaryReason(value)).toBe("session_invalid");
    }
  });

  it("stores only the allowlisted fields", () => {
    emitAuthBoundaryEvent({
      reason: "session_expired",
      preserveNextPath: true,
      nextPath: "/documents?page=2",
    });

    const stored = storedBoundary();
    expect(Object.keys(stored).sort()).toEqual([
      "nonce",
      "occurredAt",
      "preserveNextPath",
      "reason",
      "redirectTo",
    ]);
    expect(stored.reason).toBe("session_expired");
    expect(stored.preserveNextPath).toBe(true);
    expect(stored.redirectTo).toBe(
      "/login?reason=session_expired&next=%2Fdocuments%3Fpage%3D2",
    );
    expect(typeof stored.occurredAt).toBe("number");
  });

  it("never stores a free-form reason, even from an untyped caller", () => {
    const secret = "access-token-should-not-be-stored";
    const detail = emitAuthBoundaryEvent({
      reason: secret as AuthBoundaryReason,
      preserveNextPath: false,
    });

    const raw = window.localStorage.getItem(AUTH_BOUNDARY_STORAGE_KEY) ?? "";
    expect(raw).not.toContain(secret);
    expect(storedBoundary().reason).toBe("session_invalid");
    expect(detail.reason).toBe("session_invalid");
    expect(detail.redirectTo).toBe("/login?reason=session_invalid");
    expect(getAuthBoundaryMessageKey(detail.reason)).toBe("sessionInvalid");
  });

  it("narrows the reason read back from another tab", () => {
    const received: AuthBoundaryEventDetail[] = [];
    const unsubscribe = subscribeAuthBoundaryEvents((event) => {
      received.push(event);
    });
    const send = (reason: string) =>
      window.dispatchEvent(
        new StorageEvent("storage", {
          key: AUTH_BOUNDARY_STORAGE_KEY,
          newValue: JSON.stringify({
            reason,
            preserveNextPath: false,
            redirectTo: "/login?reason=signed_out",
            occurredAt: 1,
          }),
        }),
      );

    send("signed_out");
    send("<script>alert(1)</script>");
    unsubscribe();

    expect(received.map((event) => event.reason)).toEqual([
      "signed_out",
      "session_invalid",
    ]);
  });
});
