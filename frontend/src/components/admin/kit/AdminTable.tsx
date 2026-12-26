"use client";

import { useMemo, type ReactNode } from "react";
import { SlidersHorizontal } from "lucide-react";
import { useTranslations } from "next-intl";

import { RowMenu, type MenuAction } from "@/components/admin/kit/RowMenu";
import { useIsPhone } from "@/components/admin/kit/use-is-phone";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { Popover } from "@/components/ui/Popover";
import { SectionState } from "@/components/ui/SectionState";
import {
  DataTable,
  type DataTableProps,
} from "@/components/ui/table/DataTable";
import { TablePagination } from "@/components/ui/table/TablePagination";
import { TableToolbar } from "@/components/ui/table/TableToolbar";
import type { TableColumn, TableFilter } from "@/components/ui/table/types";

export type AdminTableProps<Row> = Omit<
  DataTableProps<Row>,
  "rowLabel" | "sort" | "onSortChange"
> & {
  /** Name of a row in words: select box, row menu. */
  rowLabel: (row: Row) => string;
  /** Actions at the end of a row; an empty list shows nothing. */
  rowActions?: (row: Row) => readonly MenuAction[];
  /** Filters behind the "Filters" button; `filters` stay visible (two at most). */
  moreFilters?: readonly TableFilter[];
};

/** Fields of the less common filters; the button says how many are set. */
function MoreFilters({ filters }: { filters: readonly TableFilter[] }) {
  const t = useTranslations("adminKit");
  const active = filters.filter((filter) => filter.value !== null).length;
  return (
    <div className="flex items-center gap-1">
      {active > 0 ? (
        <span className="text-app-accent text-sm">
          {t("filtersActive", { count: active })}
        </span>
      ) : null}
      <Popover
        label={t("filters")}
        icon={<SlidersHorizontal aria-hidden="true" className="h-4 w-4" />}
      >
        <div className="w-64 space-y-3 p-3">
          {filters.map((filter) => (
            <Field key={filter.id} label={filter.label}>
              <Select
                value={filter.value ?? ""}
                onChange={(event) =>
                  filter.onChange(event.target.value || null)
                }
              >
                <option value="">{t("any")}</option>
                {filter.options.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </Select>
            </Field>
          ))}
        </div>
      </Popover>
    </div>
  );
}

/** Rows as a list: name first, the other shown columns as "label: value". */
function PhoneList<Row>({
  columns,
  rows,
  rowId,
  rowLabel,
  rowActions,
  onRowOpen,
  label,
}: Pick<
  AdminTableProps<Row>,
  | "columns"
  | "rows"
  | "rowId"
  | "rowLabel"
  | "rowActions"
  | "onRowOpen"
  | "label"
>) {
  const [first, ...others] = columns.filter(
    (column, index) => index === 0 || !column.defaultHidden,
  );
  return (
    <ul aria-label={label} className="border-app-border border-t">
      {rows.map((row) => (
        <li
          key={rowId(row)}
          className="border-app-border flex items-start justify-between gap-3 border-b py-3"
        >
          <div className="min-w-0 flex-1">
            <div className="text-app-ink text-sm font-medium break-words">
              {onRowOpen ? (
                <button
                  type="button"
                  onClick={() => onRowOpen(row)}
                  className="app-focus rounded text-start"
                >
                  {first.cell(row)}
                </button>
              ) : (
                first.cell(row)
              )}
            </div>
            <dl className="mt-1 space-y-1 text-sm">
              {others.map((column) => (
                <div key={column.id} className="flex flex-wrap gap-x-2">
                  <dt className="text-app-ink-subtle">{column.header}</dt>
                  <dd className="text-app-ink-muted min-w-0 break-words">
                    {column.cell(row)}
                  </dd>
                </div>
              ))}
            </dl>
          </div>
          {rowActions ? (
            <RowMenu name={rowLabel(row)} actions={rowActions(row)} />
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/**
 * The shared table with what every admin list needs on top: a menu of actions
 * per row, less common filters behind one button, and a list on phones.
 */
export function AdminTable<Row>({
  rowActions,
  moreFilters,
  ...table
}: AdminTableProps<Row>) {
  const t = useTranslations("adminKit");
  const isPhone = useIsPhone();
  const { columns, rowLabel } = table;
  const withActions = useMemo<readonly TableColumn<Row>[]>(
    () =>
      rowActions
        ? [
            ...columns,
            {
              id: "actions",
              header: t("actions"),
              align: "end",
              cell: (row) => (
                <div
                  role="presentation"
                  onClick={(event) => event.stopPropagation()}
                  className="flex justify-end"
                >
                  <RowMenu name={rowLabel(row)} actions={rowActions(row)} />
                </div>
              ),
            },
          ]
        : columns,
    [columns, rowActions, rowLabel, t],
  );
  const toolbarActions: ReactNode =
    moreFilters || table.toolbarActions ? (
      <>
        {moreFilters ? <MoreFilters filters={moreFilters} /> : null}
        {table.toolbarActions}
      </>
    ) : undefined;

  if (!isPhone) {
    return (
      <DataTable
        {...table}
        columns={withActions}
        toolbarActions={toolbarActions}
      />
    );
  }

  const narrowed =
    Boolean(table.search?.value) ||
    [...(table.filters ?? []), ...(moreFilters ?? [])].some(
      (filter) => filter.value !== null,
    );
  return (
    <div>
      {table.search || table.filters || toolbarActions ? (
        <TableToolbar
          search={table.search}
          filters={table.filters}
          columns={[]}
          hiddenColumns={[]}
          // No column choice in a list, so this is never called.
          onToggleColumn={Boolean}
          actions={toolbarActions}
        />
      ) : null}
      <SectionState
        isLoading={table.isLoading ?? false}
        error={table.error}
        onRetry={table.onRetry}
        isEmpty={table.rows.length === 0}
        emptyTitle={narrowed ? t("noMatches") : table.emptyTitle}
        emptyDescription={narrowed ? undefined : table.emptyDescription}
        emptyAction={narrowed ? undefined : table.emptyAction}
      >
        <PhoneList {...table} rowActions={rowActions} />
        {table.paging ? <TablePagination paging={table.paging} /> : null}
      </SectionState>
    </div>
  );
}
