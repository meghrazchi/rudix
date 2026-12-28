"use client";

import { useMemo } from "react";

import { formatCategory } from "@/components/admin/permissions/permissionsShared";
import { Checkbox } from "@/components/ui/Checkbox";
import type { PermissionEntry } from "@/lib/api/roles";

/** Permissions as check boxes, grouped by area. Without `onToggle` read-only. */
export function PermissionChecklist({
  permissions,
  selected,
  onToggle,
}: {
  permissions: readonly PermissionEntry[];
  selected: ReadonlySet<string>;
  onToggle?: (permission: string) => void;
}) {
  const groups = useMemo(
    () => Object.entries(Object.groupBy(permissions, (p) => p.category)),
    [permissions],
  );
  return (
    <div className="space-y-6">
      {groups.map(([category, entries = []]) => (
        <fieldset key={category}>
          <legend className="text-app-ink mb-2.5 text-sm font-semibold">
            {formatCategory(category)}
          </legend>
          <div className="space-y-2.5">
            {entries.map((entry) => (
              <Checkbox
                key={entry.permission}
                label={entry.description || entry.permission}
                description={entry.description ? entry.permission : undefined}
                checked={selected.has(entry.permission)}
                disabled={!onToggle}
                onChange={() => onToggle?.(entry.permission)}
              />
            ))}
          </div>
        </fieldset>
      ))}
    </div>
  );
}

/** `permissions` with one of them switched. */
export function togglePermission(
  permissions: ReadonlySet<string>,
  permission: string,
): Set<string> {
  const next = new Set(permissions);
  if (!next.delete(permission)) next.add(permission);
  return next;
}
