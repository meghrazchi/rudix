import type { ReactNode } from "react";
import clsx from "clsx";
import Link from "next/link";

import { entityHref } from "./graph-format";

/** Classes of the columns that leave the table on narrow screens. */
export const FROM_SM = "hidden sm:table-cell";
export const FROM_LG = "hidden lg:table-cell";

type GraphTableProps = {
  columns: readonly { label: string; className?: string }[];
  children: ReactNode;
  footer?: ReactNode;
};

/** Plain table of the graph pages: the first column takes the space. */
export function GraphTable({ columns, children, footer }: GraphTableProps) {
  return (
    <div className="border-app-border rounded-lg border">
      <table className="w-full border-collapse text-sm">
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
                {column.label}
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

export function GraphCell({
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

/** Name of an entity that opens its page. */
export function EntityLink({
  entityId,
  name,
}: {
  entityId: string;
  name?: string | null;
}) {
  return (
    <Link
      href={entityHref(entityId)}
      dir="auto"
      title={entityId}
      className="app-focus text-app-ink rounded font-medium break-words hover:underline"
    >
      {name ?? entityId}
    </Link>
  );
}
