import clsx from "clsx";

import type { TableColumn } from "@/components/ui/table/types";

export type FigureColumn<Row> = TableColumn<Row> & {
  /** Left out on phones, where only the essential figures fit. */
  wideOnly?: boolean;
};

const cellClass = (column: FigureColumn<never>) =>
  clsx(
    "px-3 py-2.5",
    column.align === "end" ? "text-end" : "text-start",
    column.wideOnly && "hidden sm:table-cell",
  );

/**
 * Short table in the order of the answer. For lists with search, filters or
 * paging use the shared DataTable.
 */
export function FigureTable<Row>({
  label,
  columns,
  rows,
  rowId,
  onRowOpen,
}: {
  label: string;
  /** The first column names the row and opens it. */
  columns: readonly FigureColumn<Row>[];
  rows: readonly Row[];
  rowId: (row: Row) => string;
  onRowOpen?: (row: Row) => void;
}) {
  return (
    <table className="w-full text-sm tabular-nums">
      <caption className="sr-only">{label}</caption>
      <thead className="border-app-border text-app-ink-muted border-b">
        <tr>
          {columns.map((column) => (
            <th
              key={column.id}
              scope="col"
              className={clsx(cellClass(column), "font-medium")}
            >
              {column.header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={rowId(row)} className="border-app-border border-b">
            {columns.map((column, index) =>
              index === 0 ? (
                <th
                  key={column.id}
                  scope="row"
                  className={clsx(
                    cellClass(column),
                    "text-app-ink font-medium break-words",
                  )}
                >
                  {onRowOpen ? (
                    <button
                      type="button"
                      className="app-focus hover:text-app-accent rounded text-start font-medium hover:underline"
                      onClick={() => onRowOpen(row)}
                    >
                      {column.cell(row)}
                    </button>
                  ) : (
                    column.cell(row)
                  )}
                </th>
              ) : (
                <td
                  key={column.id}
                  className={clsx(cellClass(column), "text-app-ink-muted")}
                >
                  {column.cell(row)}
                </td>
              ),
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
