import type { ReactNode } from "react";

export type Detail = { label: string; value: ReactNode };

/** Things that cannot be changed here, as plain text; a dash when missing. */
export function Details({ items }: { items: readonly Detail[] }) {
  return (
    <dl className="grid gap-4 sm:grid-cols-2">
      {items.map((item) => (
        <div key={item.label} className="min-w-0">
          <dt className="text-app-ink-muted text-sm">{item.label}</dt>
          <dd className="text-app-ink mt-0.5 text-sm break-words">
            {item.value || "-"}
          </dd>
        </div>
      ))}
    </dl>
  );
}
