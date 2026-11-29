import { renderHook, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useHashToken } from "@/components/account/use-hash-token";

afterEach(() => {
  window.history.replaceState(null, "", "/");
  vi.restoreAllMocks();
});

describe("useHashToken", () => {
  it("reads the token and removes the fragment from the address bar", async () => {
    window.history.replaceState(null, "", "/reset?x=1#token=abc");
    const replace = vi.spyOn(window.history, "replaceState");
    const { result } = renderHook(() => useHashToken());
    await waitFor(() =>
      expect(result.current).toEqual({ status: "found", token: "abc" }),
    );
    expect(replace).toHaveBeenCalledWith(null, "", "/reset?x=1");
    expect(window.location.hash).toBe("");
  });

  it("reports a missing token and leaves the history alone", async () => {
    window.history.replaceState(null, "", "/reset");
    const replace = vi.spyOn(window.history, "replaceState");
    const { result } = renderHook(() => useHashToken());
    await waitFor(() => expect(result.current).toEqual({ status: "missing" }));
    expect(replace).not.toHaveBeenCalled();
  });

  it("treats a fragment without a token as missing and keeps it", async () => {
    window.history.replaceState(null, "", "/reset#other=1");
    const { result } = renderHook(() => useHashToken());
    await waitFor(() => expect(result.current).toEqual({ status: "missing" }));
    expect(window.location.hash).toBe("#other=1");
  });

  it("keeps the token when strict mode runs the effect twice", async () => {
    window.history.replaceState(null, "", "/reset#token=strict");
    const { result } = renderHook(() => useHashToken(), {
      wrapper: StrictMode,
    });
    await waitFor(() =>
      expect(result.current).toEqual({ status: "found", token: "strict" }),
    );
    expect(window.location.hash).toBe("");
  });
});
