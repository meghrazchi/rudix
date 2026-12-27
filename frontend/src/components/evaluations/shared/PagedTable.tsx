"use client";

import {
  AdminTable,
  type AdminTableProps,
} from "@/components/admin/kit/AdminTable";
import {
  readPage,
  useUrlState,
} from "@/components/evaluations/shared/use-url-state";

const PAGE_SIZE = 25;

/** A complete list cut into pages; the page is part of the address. */
export function PagedTable<Row>({
  rows,
  columns,
  rowLabel,
  ...table
}: Omit<AdminTableProps<Row>, "paging" | "rowLabel"> & {
  /** Only a menu per row needs the name of a row. */
  rowLabel?: AdminTableProps<Row>["rowLabel"];
}) {
  const { read, write } = useUrlState();
  const single = rows.length <= PAGE_SIZE;
  const pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const page = Math.min(readPage(read("page")), pageCount);
  return (
    <AdminTable
      {...table}
      rowLabel={rowLabel ?? table.rowId}
      columnChoice={false}
      // Sorting would only order the rows of one page.
      columns={
        single
          ? columns
          : columns.map((column) => ({ ...column, sortValue: undefined }))
      }
      rows={rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE)}
      paging={
        single
          ? undefined
          : {
              kind: "pages",
              page,
              pageSize: PAGE_SIZE,
              total: rows.length,
              onPageChange: (next) => write({ page: String(next) }),
            }
      }
    />
  );
}
