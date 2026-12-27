"use client";

import { useCallback } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

/** Filters and pages of a list live in the address, so a view can be linked. */
export function useUrlState(): {
  read: (name: string) => string | null;
  write: (patch: Record<string, string | null>) => void;
} {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const read = useCallback((name: string) => params.get(name), [params]);
  const write = useCallback(
    (patch: Record<string, string | null>) => {
      const next = new URLSearchParams(params.toString());
      for (const [name, value] of Object.entries(patch)) {
        if (value) next.set(name, value);
        else next.delete(name);
      }
      const query = next.toString();
      router.replace(query ? `${pathname}?${query}` : pathname, {
        scroll: false,
      });
    },
    [params, pathname, router],
  );
  return { read, write };
}

/** Page number in the address: 1 for anything else. */
export function readPage(value: string | null): number {
  const page = Number(value);
  return Number.isInteger(page) && page > 0 ? page : 1;
}
