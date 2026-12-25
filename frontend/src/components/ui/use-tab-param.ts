"use client";

import { useCallback } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

/**
 * Active tab kept in the URL (`?tab=...`), so a tab can be linked, bookmarked
 * and reached with the back button. Unknown values fall back to the first id.
 */
export function useTabParam<T extends string>(
  ids: readonly T[],
  param = "tab",
): [T, (next: T) => void] {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const requested = searchParams.get(param);
  const active = ids.find((id) => id === requested) ?? ids[0];

  const select = useCallback(
    (next: T) => {
      const query = new URLSearchParams(searchParams.toString());
      query.set(param, next);
      router.replace(`${pathname}?${query.toString()}`, { scroll: false });
    },
    [param, pathname, router, searchParams],
  );

  return [active, select];
}
