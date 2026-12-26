import { act, renderHook } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";

import { useIsOffline } from "@/components/chat/hooks/useIsOffline";

afterEach(() => vi.restoreAllMocks());

it("follows the network state of the browser", () => {
  const online = vi.spyOn(navigator, "onLine", "get").mockReturnValue(true);
  const { result, unmount } = renderHook(() => useIsOffline());
  expect(result.current).toBe(false);
  online.mockReturnValue(false);
  act(() => void window.dispatchEvent(new Event("offline")));
  expect(result.current).toBe(true);
  unmount();
});

it("assumes a network on the server", () => {
  function Probe() {
    return <>{useIsOffline() ? "offline" : "online"}</>;
  }
  expect(renderToString(<Probe />)).toBe("online");
});
