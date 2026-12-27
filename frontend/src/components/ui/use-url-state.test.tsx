import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  useUrlFilter,
  useUrlFilters,
  useUrlPage,
  useUrlState,
} from "@/components/ui/use-url-state";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
}));

const open = (search: string) =>
  window.history.replaceState(null, "", `/admin/list${search}`);

beforeEach(() => open(""));

describe("state in the address", () => {
  it("starts with the address, follows changes and leaves the rest alone", () => {
    open("?q=plan&tab=failed#top");
    const { result } = renderHook(() => useUrlState("q", ""));
    expect(result.current[0]).toBe("plan");
    act(() => result.current[1]("budget 2027"));
    expect(result.current[0]).toBe("budget 2027");
    expect(window.location.search).toBe("?q=budget+2027&tab=failed");
    expect(window.location.hash).toBe("#top");
    act(() => result.current[1](""));
    expect(window.location.search).toBe("?tab=failed");
  });

  it("drops a value it does not know", () => {
    open("?status=nonsense");
    const status = ["open", "done"] as const;
    const { result } = renderHook(() => useUrlFilter("status", status));
    expect(result.current[0]).toBeNull();
    act(() => result.current[1]("done"));
    expect(window.location.search).toBe("?status=done");
    expect(
      renderHook(() => useUrlFilter("status", status)).result.current[0],
    ).toBe("done");
    act(() => result.current[1](null));
    expect(window.location.search).toBe("");
  });

  it("keeps the page number and hides the first one", () => {
    open("?page=3");
    const { result } = renderHook(() => useUrlPage());
    expect(result.current[0]).toBe(3);
    act(() => result.current[1](1));
    expect(window.location.search).toBe("");
    open("?page=-2");
    expect(renderHook(() => useUrlPage()).result.current[0]).toBe(1);
    open("?page=x");
    expect(renderHook(() => useUrlPage()).result.current[0]).toBe(1);
  });

  it("holds several filters as one object, with a prefix of their own", () => {
    const allowed = { status: ["open", "done"], owner: null };
    open("?list_status=nonsense&list_owner=u1&status=open");
    const { result } = renderHook(() => useUrlFilters(allowed, "list_"));
    expect(result.current[0]).toEqual({ owner: "u1" });
    act(() => result.current[1]({ status: "done", owner: null }));
    expect(result.current[0]).toEqual({ status: "done" });
    expect(window.location.search).toBe("?list_status=done&status=open");
    expect(renderHook(() => useUrlFilters(allowed)).result.current[0]).toEqual({
      status: "open",
    });
  });
});
