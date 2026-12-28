import { useSyncExternalStore } from "react";
import { vi } from "vitest";

/**
 * `next/navigation` whose address really changes, for pages with URL tabs:
 *
 *   vi.mock("next/navigation", () => import("@/test/live-navigation"));
 *   beforeEach(() => setAddress("/admin/people/members?tab=invitations"));
 */
let address = "/";
const listeners = new Set<() => void>();

export function setAddress(next: string): void {
  address = next;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

const read = () => address;
const useAddress = () => useSyncExternalStore(subscribe, read, read);

const router = {
  push: setAddress,
  replace: (next: string) => setAddress(next),
  prefetch: vi.fn(),
  back: vi.fn(),
  forward: vi.fn(),
  refresh: vi.fn(),
};

export const useRouter = () => router;
export const usePathname = () => useAddress().split("?")[0];
export const useSearchParams = () =>
  new URLSearchParams(useAddress().split("?")[1] ?? "");
export const redirect = vi.fn();
export const notFound = vi.fn();

/** The address after links and redirects of the page. */
export const currentAddress = read;
