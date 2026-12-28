"use client";

import { useMemo, useState, type ReactNode } from "react";
import { ArrowDown, ArrowUp, ChevronsUpDown } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { Checkbox } from "@/components/ui/Checkbox";
import { SectionState } from "@/components/ui/SectionState";
import { TablePagination } from "@/components/ui/table/TablePagination";
import { TableToolbar } from "@/components/ui/table/TableToolbar";
import type {
  TableColumn,
  TableFilter,
  TablePaging,
  TableSearch,
  TableSort,
} from "@/components/ui/table/types";
import {
  nextSort,
  sortRows,
  useHiddenColumns,
  useRowSelection,
} from "@/components/ui/table/use-table-state";

export type DataTableProps<Row> = {
  /** Accessible name of the table. */
  label: string;
  /** The first column names the row; it opens the row and cannot be hidden. */
  columns: readonly TableColumn<Row>[];
  rows: readonly Row[];
  rowId: (row: Row) => string;
  /** Name of a row in words, for the select box (with `bulkActions`). */
  rowLabel?: (row: Row) => string;
  /** Opens the detail drawer (or page) of a row. */
  onRowOpen?: (row: Row) => void;
  search?: TableSearch;
  filters?: readonly TableFilter[];
  toolbarActions?: ReactNode;
  /** Server-side sorting: pass both. Without them the rows sort on the client. */
  sort?: TableSort | null;
  onSortChange?: (sort: TableSort | null) => void;
  paging?: TablePaging;
  /** Buttons for the selected rows; without it there are no select boxes. */
  bulkActions?: (selectedIds: string[], clear: () => void) => ReactNode;
  /** False for small tables where nobody needs to hide a column. */
  columnChoice?: boolean;
  /** Remembers the chosen columns in this browser. */
  storageKey?: string;
  isLoading?: boolean;
  error?: unknown;
  onRetry?: () => void;
  emptyTitle?: string;
  emptyDescription?: string;
  emptyAction?: ReactNode;
};

const SORT_ICON = { asc: ArrowUp, desc: ArrowDown } as const;

export function DataTable<Row>({
  label,
  columns,
  rows,
  rowId,
  rowLabel,
  onRowOpen,
  search,
  filters,
  toolbarActions,
  sort: controlledSort,
  onSortChange,
  paging,
  bulkActions,
  columnChoice = true,
  storageKey,
  isLoading = false,
  error,
  onRetry,
  emptyTitle,
  emptyDescription,
  emptyAction,
}: DataTableProps<Row>) {
  const t = useTranslations("ui");
  const [localSort, setLocalSort] = useState<TableSort | null>(null);
  const sort = onSortChange ? (controlledSort ?? null) : localSort;
  const sortedRows = useMemo(
    () => (onSortChange ? rows : sortRows(rows, columns, localSort)),
    [columns, localSort, onSortChange, rows],
  );
  const { hidden, toggle: toggleColumn } = useHiddenColumns(
    columns,
    storageKey,
  );
  const shownColumns = columns.filter(
    (column, index) => index === 0 || !hidden.includes(column.id),
  );
  const ids = useMemo(() => sortedRows.map(rowId), [rowId, sortedRows]);
  const selection = useRowSelection(ids);
  const narrowed =
    Boolean(search?.value) ||
    Boolean(
      filters?.some(
        (filter) => filter.value !== null && filter.value !== filter.initial,
      ),
    );

  return (
    <div>
      <TableToolbar
        search={search}
        filters={filters}
        columns={columnChoice && rows.length > 0 ? columns : []}
        hiddenColumns={hidden}
        onToggleColumn={toggleColumn}
        actions={toolbarActions}
      />
      {bulkActions && selection.selectedIds.length > 0 ? (
        <div
          role="group"
          aria-label={t("table.bulkActions")}
          className="bg-app-accent-soft mb-3 flex flex-wrap items-center gap-3 rounded-lg px-3 py-2 text-sm"
        >
          <span aria-live="polite" className="text-app-ink font-medium">
            {t("table.selected", { count: selection.selectedIds.length })}
          </span>
          {bulkActions(selection.selectedIds, selection.clear)}
          <button
            type="button"
            onClick={selection.clear}
            className="app-focus text-app-accent ms-auto rounded font-medium hover:underline"
          >
            {t("table.clearSelection")}
          </button>
        </div>
      ) : null}
      <SectionState
        isLoading={isLoading}
        error={error}
        onRetry={onRetry}
        isEmpty={rows.length === 0}
        emptyTitle={narrowed ? t("table.noMatches") : emptyTitle}
        emptyDescription={
          narrowed ? t("table.noMatchesHint") : emptyDescription
        }
        emptyAction={narrowed ? undefined : emptyAction}
      >
        <div className="border-app-border overflow-x-auto rounded-lg border">
          <table className="w-full text-sm">
            <caption className="sr-only">{label}</caption>
            <thead className="bg-app-subtle text-app-ink-muted">
              <tr>
                {bulkActions ? (
                  <th scope="col" className="w-10 ps-4 text-start">
                    <Checkbox
                      hideLabel
                      label={t("table.selectAll")}
                      checked={selection.allSelected}
                      onChange={selection.toggleAll}
                    />
                  </th>
                ) : null}
                {shownColumns.map((column) => {
                  const sortable = Boolean(column.sortValue) || column.sortable;
                  const direction =
                    sort?.columnId === column.id ? sort.direction : null;
                  const SortIcon = direction
                    ? SORT_ICON[direction]
                    : ChevronsUpDown;
                  return (
                    <th
                      key={column.id}
                      scope="col"
                      aria-sort={
                        direction === null
                          ? undefined
                          : direction === "asc"
                            ? "ascending"
                            : "descending"
                      }
                      className={clsx(
                        "px-4 py-2.5 font-medium whitespace-nowrap",
                        column.hideOnPhone && "max-sm:hidden",
                        column.align === "end" ? "text-end" : "text-start",
                      )}
                    >
                      {sortable ? (
                        <button
                          type="button"
                          onClick={() =>
                            (onSortChange ?? setLocalSort)(
                              nextSort(sort, column.id),
                            )
                          }
                          className="app-focus hover:text-app-ink inline-flex items-center gap-1 rounded"
                        >
                          {column.header}
                          <SortIcon
                            aria-hidden="true"
                            className="h-3.5 w-3.5"
                          />
                        </button>
                      ) : (
                        column.header
                      )}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {sortedRows.map((row, rowIndex) => {
                const id = ids[rowIndex];
                return (
                  <tr
                    key={id}
                    // The button in the first cell is the keyboard way in.
                    onClick={onRowOpen ? () => onRowOpen(row) : undefined}
                    className={clsx(
                      "border-app-border border-t",
                      onRowOpen && "hover:bg-app-subtle cursor-pointer",
                    )}
                  >
                    {bulkActions ? (
                      <td
                        className="ps-4"
                        onClick={(event) => event.stopPropagation()}
                      >
                        <Checkbox
                          hideLabel
                          label={t("table.selectRow", {
                            row: rowLabel?.(row) ?? id,
                          })}
                          checked={selection.selectedIds.includes(id)}
                          onChange={() => selection.toggle(id)}
                        />
                      </td>
                    ) : null}
                    {shownColumns.map((column, index) => (
                      <td
                        key={column.id}
                        className={clsx(
                          "px-4 py-3",
                          column.hideOnPhone && "max-sm:hidden",
                          column.align === "end" && "text-end tabular-nums",
                          index === 0 ? "text-app-ink" : "text-app-ink-muted",
                        )}
                      >
                        {index === 0 && onRowOpen ? (
                          <button
                            type="button"
                            onClick={(event) => {
                              event.stopPropagation();
                              onRowOpen(row);
                            }}
                            className="app-focus rounded text-start font-medium"
                          >
                            {column.cell(row)}
                          </button>
                        ) : (
                          column.cell(row)
                        )}
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {paging ? <TablePagination paging={paging} /> : null}
      </SectionState>
    </div>
  );
}
