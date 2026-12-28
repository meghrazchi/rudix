import type { ReactNode } from "react";

import { Section } from "@/components/admin/kit/Section";

/** Amounts by name as a short list, for details nobody needs a chart for. */
export function NumberRows({
  title,
  rows,
  empty,
}: {
  title: string;
  rows: readonly (readonly [string, ReactNode])[];
  empty: string;
}) {
  return (
    <Section title={title}>
      {rows.length === 0 ? (
        <p className="text-app-ink-subtle text-sm">{empty}</p>
      ) : (
        <dl className="border-app-border border-t text-sm">
          {rows.map(([label, value]) => (
            <div
              key={label}
              className="border-app-border flex justify-between gap-4 border-b py-2"
            >
              <dt className="text-app-ink-muted min-w-0 break-words">
                {label}
              </dt>
              <dd className="text-app-ink text-end">{value}</dd>
            </div>
          ))}
        </dl>
      )}
    </Section>
  );
}
