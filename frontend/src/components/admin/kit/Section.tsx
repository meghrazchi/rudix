import type { ReactNode } from "react";

/** Part of a page: heading, one line, optional actions, content. No box. */
export function Section({
  title,
  description,
  actions,
  children,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-label={title}>
      <div className="mb-3 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h2 className="text-app-ink text-base font-semibold">{title}</h2>
          {description ? (
            <p className="text-app-ink-muted mt-1 max-w-2xl text-sm">
              {description}
            </p>
          ) : null}
        </div>
        {actions ? (
          <div className="flex flex-wrap items-center gap-2">{actions}</div>
        ) : null}
      </div>
      {children}
    </section>
  );
}

/** Label and value pairs without a frame. */
export function Facts({
  items,
  columns = 2,
}: {
  items: readonly { label: string; value: ReactNode }[];
  columns?: 1 | 2 | 3;
}) {
  const grid = { 1: "", 2: "sm:grid-cols-2", 3: "sm:grid-cols-3" }[columns];
  return (
    <dl className={`grid gap-x-8 gap-y-4 text-sm ${grid}`}>
      {items.map((item) => (
        <div key={item.label} className="min-w-0">
          <dt className="text-app-ink-subtle">{item.label}</dt>
          <dd className="text-app-ink mt-0.5 break-words">{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Expert options and raw details, closed until asked for. */
export function Disclosure({
  label,
  children,
  defaultOpen = false,
}: {
  label: string;
  children: ReactNode;
  defaultOpen?: boolean;
}) {
  return (
    <details open={defaultOpen} className="border-app-border border-t py-3">
      <summary className="app-focus text-app-ink cursor-pointer rounded text-sm font-medium">
        {label}
      </summary>
      <div className="pt-4">{children}</div>
    </details>
  );
}
