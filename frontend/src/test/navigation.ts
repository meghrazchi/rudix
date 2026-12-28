import { useSyncExternalStore } from "react";
import { vi, type Mock } from "vitest";

export type MockNavigationState = {
  pathname: string;
  searchParams: URLSearchParams;
  push: Mock;
  replace: Mock;
  prefetch: Mock;
  refresh: Mock;
  back: Mock;
};

export function createMockNavigationState(
  initial: Partial<Pick<MockNavigationState, "pathname" | "searchParams">> = {},
): MockNavigationState {
  return {
    pathname: initial.pathname ?? "/",
    searchParams: initial.searchParams ?? new URLSearchParams(),
    push: vi.fn(),
    replace: vi.fn(),
    prefetch: vi.fn(),
    refresh: vi.fn(),
    back: vi.fn(),
  };
}

export function buildNextNavigationMock(state: MockNavigationState) {
  return {
    usePathname: () => state.pathname,
    useSearchParams: () => state.searchParams,
    useRouter: () => ({
      push: state.push,
      replace: state.replace,
      prefetch: state.prefetch,
      refresh: state.refresh,
      back: state.back,
    }),
  };
}

/**
 * A router whose `replace` and `push` change the address of the test window and
 * render again, for pages with tabs in the URL. Set the start address with
 * `window.history.replaceState(null, "", "/page?tab=second")`.
 */
export function buildLiveNavigationMock() {
  const listeners = new Set<() => void>();
  const subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
  };
  const go = (href: string) => {
    window.history.replaceState(null, "", href);
    listeners.forEach((listener) => listener());
  };
  const router = { push: go, replace: go, prefetch: () => undefined };
  return {
    usePathname: () =>
      useSyncExternalStore(subscribe, () => window.location.pathname),
    useSearchParams: () =>
      new URLSearchParams(
        useSyncExternalStore(subscribe, () => window.location.search),
      ),
    useRouter: () => router,
  };
}
