"use client";

import { useState } from "react";

import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";

export const GRAPH_PAGE_SIZE = 20;

/**
 * Filters and page of a graph list. The list follows the fields shortly after
 * the last change, so there is no button to apply them.
 */
export function useGraphFilters<T extends Record<string, string>>(initial: T) {
  const [state, setState] = useState({ filters: initial, page: 0 });
  const applied = useDebouncedValue(state);
  return {
    filters: state.filters,
    applied,
    isFiltered: Object.keys(initial).some(
      (key) => state.filters[key] !== initial[key],
    ),
    /** A changed filter starts again at the first page. */
    setFilter: (key: keyof T, value: string) =>
      setState((current) => ({
        filters: { ...current.filters, [key]: value },
        page: 0,
      })),
    setPage: (page: number) => setState((current) => ({ ...current, page })),
    clear: () => setState({ filters: initial, page: 0 }),
  };
}
