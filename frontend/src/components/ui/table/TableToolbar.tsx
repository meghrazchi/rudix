"use client";

import type { ReactNode } from "react";
import { Columns3, Search, X } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { Checkbox } from "@/components/ui/Checkbox";
import { IconButton } from "@/components/ui/IconButton";
import { Input } from "@/components/ui/Input";
import { Popover } from "@/components/ui/Popover";
import type { TableFilter, TableSearch } from "@/components/ui/table/types";

/** A filter as a chip: a native select, plus "remove" once a value is set. */
export function FilterChip({ filter }: { filter: TableFilter }) {
  const t = useTranslations("ui");
  const active = filter.value !== null;
  return (
    <div
      className={clsx(
        "inline-flex h-9 items-center rounded-lg border text-sm",
        active
          ? "border-app-accent bg-app-accent-soft text-app-accent"
          : "border-app-border-control text-app-ink-muted",
      )}
    >
      <select
        aria-label={filter.label}
        value={filter.value ?? ""}
        onChange={(event) => filter.onChange(event.target.value || null)}
        className="app-focus h-full cursor-pointer rounded-lg bg-transparent ps-3 pe-2 font-medium"
      >
        <option value="">{filter.label}</option>
        {filter.options.map((option) => (
          <option key={option.value} value={option.value}>
            {`${filter.label}: ${option.label}`}
          </option>
        ))}
      </select>
      {active ? (
        <IconButton
          label={t("table.removeFilter", { filter: filter.label })}
          icon={<X aria-hidden="true" className="h-3.5 w-3.5" />}
          size="sm"
          onClick={() => filter.onChange(null)}
        />
      ) : null}
    </div>
  );
}

export type TableToolbarProps = {
  search?: TableSearch;
  filters?: readonly TableFilter[];
  columns: readonly { id: string; header: string }[];
  hiddenColumns: readonly string[];
  onToggleColumn: (columnId: string) => void;
  /** Export or other list-wide actions. */
  actions?: ReactNode;
};

export function TableToolbar({
  search,
  filters = [],
  columns,
  hiddenColumns,
  onToggleColumn,
  actions,
}: TableToolbarProps) {
  const t = useTranslations("ui");
  const anyFilter = filters.some((filter) => filter.value !== null);
  return (
    <div className="mb-3 flex flex-wrap items-center gap-2">
      {search ? (
        <div className="relative w-full sm:w-72">
          <Search
            aria-hidden="true"
            className="text-app-ink-subtle pointer-events-none absolute start-3 top-2.5 h-4 w-4"
          />
          <Input
            type="search"
            aria-label={search.placeholder}
            placeholder={search.placeholder}
            value={search.value}
            onChange={(event) => search.onChange(event.target.value)}
            className="ps-9"
          />
        </div>
      ) : null}
      {filters.map((filter) => (
        <FilterChip key={filter.id} filter={filter} />
      ))}
      {anyFilter ? (
        <button
          type="button"
          onClick={() => filters.forEach((filter) => filter.onChange(null))}
          className="app-focus text-app-accent rounded px-1 text-sm font-medium hover:underline"
        >
          {t("table.clearFilters")}
        </button>
      ) : null}
      <div className="ms-auto flex items-center gap-2">
        {actions}
        {columns.length > 1 ? (
          <Popover
            label={t("table.columns")}
            icon={<Columns3 aria-hidden="true" className="h-4 w-4" />}
          >
            <fieldset className="space-y-2.5 p-3">
              <legend className="text-app-ink-muted mb-2.5 text-sm font-medium">
                {t("table.columns")}
              </legend>
              {/* The first column names the row, so it always stays. */}
              {columns.slice(1).map((column) => (
                <Checkbox
                  key={column.id}
                  label={column.header}
                  checked={!hiddenColumns.includes(column.id)}
                  onChange={() => onToggleColumn(column.id)}
                />
              ))}
            </fieldset>
          </Popover>
        ) : null}
      </div>
    </div>
  );
}
