import type { ReactNode } from "react";
import clsx from "clsx";

/** Classes of the columns that leave the table on narrow screens. */
export const FROM_SM = "hidden sm:table-cell";
export const FROM_LG = "hidden lg:table-cell";

type PlainTableProps = {
  /** Accessible name, when no heading names the table. */
  label?: string;
  columns: readonly {
    label: string;
    className?: string;
    /** Names the column for screen readers only (row menus). */
    srOnly?: boolean;
  }[];
  children: ReactNode;
  footer?: ReactNode;
};

/** Plain bordered table: name first, columns leave it on narrow screens. */
export function PlainTable({
  label,
  columns,
  children,
  footer,
}: PlainTableProps) {
  return (
    <div className="border-app-border rounded-lg border">
      <table aria-label={label} className="w-full border-collapse text-sm">
        <thead className="border-app-border border-b">
          <tr className="text-app-ink-muted">
            {columns.map((column) => (
              <th
                key={column.label}
                scope="col"
                className={clsx(
                  "px-4 py-2.5 text-start font-medium",
                  column.className,
                )}
              >
                {column.srOnly ? (
                  <span className="sr-only">{column.label}</span>
                ) : (
                  column.label
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-app-border divide-y">{children}</tbody>
      </table>
      {footer}
    </div>
  );
}

export function PlainCell({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <td className={clsx("text-app-ink-muted px-4 py-3 align-top", className)}>
      {children}
    </td>
  );
}
