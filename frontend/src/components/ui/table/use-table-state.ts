"use client";

import { useCallback, useMemo, useState } from "react";

import type { TableColumn, TableSort } from "@/components/ui/table/types";

const STORAGE_PREFIX = "rudix.table.";

function readHidden(storageKey: string | undefined): string[] | null {
  if (!storageKey || typeof window === "undefined") return null;
  try {
    const parsed: unknown = JSON.parse(
      window.localStorage.getItem(`${STORAGE_PREFIX}${storageKey}`) ?? "null",
    );
    return Array.isArray(parsed)
      ? parsed.filter((id): id is string => typeof id === "string")
      : null;
  } catch {
    return null;
  }
}

/** Columns the person hid, remembered per table when it has a `storageKey`. */
export function useHiddenColumns<Row>(
  columns: readonly TableColumn<Row>[],
  storageKey?: string,
) {
  const [hidden, setHidden] = useState<readonly string[]>(
    () =>
      readHidden(storageKey) ??
      columns.filter((column) => column.defaultHidden).map(({ id }) => id),
  );
  const toggle = useCallback(
    (columnId: string) => {
      const next = hidden.includes(columnId)
        ? hidden.filter((id) => id !== columnId)
        : [...hidden, columnId];
      setHidden(next);
      if (!storageKey) return;
      try {
        window.localStorage.setItem(
          `${STORAGE_PREFIX}${storageKey}`,
          JSON.stringify(next),
        );
      } catch {
        // Storage is full or blocked: the choice lasts until the page closes.
      }
    },
    [hidden, storageKey],
  );
  return { hidden, toggle };
}

function compareValues(
  a: string | number | null,
  b: string | number | null,
): number {
  if (typeof a === "number" && typeof b === "number") return a - b;
  return String(a).localeCompare(String(b), undefined, { numeric: true });
}

/** Client-side order. Rows without a value stay last in both directions. */
export function sortRows<Row>(
  rows: readonly Row[],
  columns: readonly TableColumn<Row>[],
  sort: TableSort | null,
): readonly Row[] {
  const read = columns.find(({ id }) => id === sort?.columnId)?.sortValue;
  if (!sort || !read) return rows;
  const factor = sort.direction === "asc" ? 1 : -1;
  return [...rows].sort((left, right) => {
    const a = read(left);
    const b = read(right);
    if (a === null || b === null) {
      return Number(a === null) - Number(b === null);
    }
    return factor * compareValues(a, b);
  });
}

/** First click ascending, second descending, third back to the default order. */
export function nextSort(
  current: TableSort | null,
  columnId: string,
): TableSort | null {
  if (current?.columnId !== columnId) return { columnId, direction: "asc" };
  return current.direction === "asc" ? { columnId, direction: "desc" } : null;
}

/** Selected rows, limited to the rows on screen so a hidden row never acts. */
export function useRowSelection(visibleIds: readonly string[]) {
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const selectedIds = useMemo(
    () => visibleIds.filter((id) => selected.has(id)),
    [selected, visibleIds],
  );
  const toggle = useCallback((id: string) => {
    setSelected((previous) => {
      const next = new Set(previous);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  }, []);
  const allSelected =
    visibleIds.length > 0 && selectedIds.length === visibleIds.length;
  const toggleAll = useCallback(() => {
    setSelected(allSelected ? new Set() : new Set(visibleIds));
  }, [allSelected, visibleIds]);
  const clear = useCallback(() => setSelected(new Set()), []);
  return { selectedIds, allSelected, toggle, toggleAll, clear };
}
