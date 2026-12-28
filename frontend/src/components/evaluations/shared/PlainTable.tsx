"use client";

import {
  AdminTable,
  type AdminTableProps,
} from "@/components/admin/kit/AdminTable";

/** A table without a menu per row, so nothing has to name a row. */
export function PlainTable<Row>(
  props: Omit<AdminTableProps<Row>, "rowLabel" | "rowActions">,
) {
  return <AdminTable columnChoice={false} {...props} rowLabel={props.rowId} />;
}
