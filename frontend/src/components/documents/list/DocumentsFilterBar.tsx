"use client";

import { Search, SlidersHorizontal } from "lucide-react";

import type {
  FileTypeFilter,
  FreshnessFilter,
  QualityFilter,
  StatusFilter,
} from "@/components/documents/list/documents-list-format";
import type { DocumentsPageController } from "@/components/documents/list/useDocumentsPage";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Popover } from "@/components/ui/Popover";
import type { DocumentSortBy, SortOrder } from "@/lib/api/documents";

function FilterSelect<T extends string>({
  label,
  value,
  options,
  onChange,
  hideLabel,
}: {
  label: string;
  value: T;
  options: readonly { value: string; label: string }[];
  onChange: (value: T) => void;
  hideLabel?: boolean;
}) {
  return (
    <Field label={label} hideLabel={hideLabel}>
      <Select
        value={value}
        onChange={(event) => onChange(event.target.value as T)}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </Select>
    </Field>
  );
}

/** Search and status in sight; type, freshness, quality and sort in a panel. */
export function DocumentsFilterBar({ ctl }: { ctl: DocumentsPageController }) {
  const { tp, setOffset } = ctl;
  /** A changed filter starts at the first page again. */
  const fromStart =
    <T,>(set: (value: T) => void) =>
    (value: T) => {
      setOffset(0);
      set(value);
    };
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="relative w-full sm:w-72">
        <Search
          aria-hidden="true"
          className="text-app-ink-subtle pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2"
        />
        <Input
          type="search"
          aria-label={tp("searchLabel")}
          value={ctl.filenameSearch}
          onChange={(event) => ctl.setFilenameSearch(event.target.value)}
          placeholder={tp("searchPlaceholder")}
          className="ps-9!"
        />
      </div>
      <div className="w-44">
        <FilterSelect<StatusFilter>
          hideLabel
          label={tp("statusLabel")}
          value={ctl.statusFilter}
          options={ctl.statusFilterOptions}
          onChange={fromStart(ctl.setStatusFilter)}
        />
      </div>
      <div className="ms-auto sm:ms-0">
        <Popover
          label={tp("filters")}
          icon={<SlidersHorizontal aria-hidden="true" className="h-4 w-4" />}
        >
          <div className="w-64 space-y-3 p-4">
            <FilterSelect<FileTypeFilter>
              label={tp("typeLabel")}
              value={ctl.fileTypeFilter}
              options={ctl.fileTypeFilterOptions}
              onChange={fromStart(ctl.setFileTypeFilter)}
            />
            <FilterSelect<FreshnessFilter>
              label={tp("freshnessLabel")}
              value={ctl.freshnessFilter}
              options={ctl.freshnessFilterOptions}
              onChange={fromStart(ctl.setFreshnessFilter)}
            />
            <FilterSelect<QualityFilter>
              label={tp("qualityLabel")}
              value={ctl.qualityFilter}
              options={ctl.qualityFilterOptions}
              onChange={fromStart(ctl.setQualityFilter)}
            />
            <FilterSelect<DocumentSortBy>
              label={tp("sortLabel")}
              value={ctl.sortBy}
              options={ctl.sortByOptions}
              onChange={fromStart(ctl.setSortBy)}
            />
            <FilterSelect<SortOrder>
              label={tp("orderLabel")}
              value={ctl.sortOrder}
              options={[
                { value: "desc", label: tp("orderDesc") },
                { value: "asc", label: tp("orderAsc") },
              ]}
              onChange={fromStart(ctl.setSortOrder)}
            />
          </div>
        </Popover>
      </div>
      {ctl.isFiltered ? (
        <Button variant="ghost" size="sm" onClick={ctl.clearFilters}>
          {tp("clearFilters")}
        </Button>
      ) : null}
      {/* A cursor-paged list says so under the table, next to "Load more". */}
      {ctl.cursorMode ? null : (
        <p className="text-app-ink-muted ms-auto text-sm">
          {tp("showing", {
            shown: ctl.documents.length,
            total: ctl.totalDocumentsCount,
          })}
        </p>
      )}
    </div>
  );
}
