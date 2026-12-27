"use client";

import { useCallback, useState } from "react";
import { useSearchParams } from "next/navigation";

/**
 * A search, filter or page number that stays in the address (`?status=open`),
 * so that a view survives a reload and can be sent to someone. Works like
 * `useState`: typing changes the screen at once, the address follows without a
 * new history entry. `allowed` drops values an old or edited link brings.
 */
export function useUrlState(
  param: string,
  initial: string,
): [string, (next: string) => void];
export function useUrlState<T extends string>(
  param: string,
  initial: T,
  allowed: readonly T[] | undefined,
): [T, (next: T) => void];
export function useUrlState<T extends string>(
  param: string,
  initial: T,
  allowed?: readonly T[],
): [T, (next: T) => void] {
  const searchParams = useSearchParams();
  const [value, setValue] = useState<T>(() => {
    const requested = searchParams.get(param) as T | null;
    if (requested === null) return initial;
    return !allowed || allowed.includes(requested) ? requested : initial;
  });
  const change = useCallback(
    (next: T) => {
      setValue(next);
      const url = new URL(window.location.href);
      if (next === initial) url.searchParams.delete(param);
      else url.searchParams.set(param, next);
      window.history.replaceState(window.history.state, "", url);
    },
    [initial, param],
  );
  return [value, change];
}

/** `useUrlState` for a filter whose "nothing chosen" is null. */
export function useUrlFilter<T extends string>(
  param: string,
  allowed?: readonly T[],
): [T | null, (next: T | null) => void] {
  const [value, setValue] = useUrlState<T | "">(param, "", allowed);
  const change = useCallback(
    (next: T | null) => setValue(next ?? ""),
    [setValue],
  );
  return [value || null, change];
}

/** `useUrlState` for the page number of a list; the first page is not shown. */
export function useUrlPage(param = "page"): [number, (next: number) => void] {
  const [value, setValue] = useUrlState(param, "1");
  const change = useCallback(
    (next: number) => setValue(String(next)),
    [setValue],
  );
  return [Math.max(1, Number.parseInt(value, 10) || 1), change];
}

type FilterValues<K extends string> = Partial<Record<K, string>>;

/**
 * Several filters as one object that holds only the ones in use. `allowed`
 * lists the values of each filter; null accepts any text.
 */
export function useUrlFilters<K extends string>(
  allowed: Readonly<Record<K, readonly string[] | null>>,
  prefix = "",
): [FilterValues<K>, (changed: Partial<Record<K, string | null>>) => void] {
  const searchParams = useSearchParams();
  const [values, setValues] = useState<FilterValues<K>>(() => {
    const found: FilterValues<K> = {};
    for (const key of Object.keys(allowed) as K[]) {
      const requested = searchParams.get(prefix + key);
      if (requested && (allowed[key]?.includes(requested) ?? true)) {
        found[key] = requested;
      }
    }
    return found;
  });
  const change = useCallback(
    (changed: Partial<Record<K, string | null>>) => {
      setValues((current) => {
        const next = { ...current };
        for (const key of Object.keys(changed) as K[]) {
          const value = changed[key];
          if (value) next[key] = value;
          else delete next[key];
        }
        return next;
      });
      const url = new URL(window.location.href);
      for (const key of Object.keys(changed) as K[]) {
        const value = changed[key];
        if (value) url.searchParams.set(prefix + key, value);
        else url.searchParams.delete(prefix + key);
      }
      window.history.replaceState(window.history.state, "", url);
    },
    [prefix],
  );
  return [values, change];
}
