import clsx from "clsx";

export type Fact = { label: string; value: string | null };

/** Secondary figures as plain text; a missing value shows a dash. */
export function FactList({
  facts,
  inDrawer = false,
}: {
  facts: readonly Fact[];
  /** At most three columns, for a drawer. */
  inDrawer?: boolean;
}) {
  return (
    <dl
      className={clsx(
        "border-app-border grid grid-cols-2 gap-x-6 gap-y-4 border-y py-4 sm:grid-cols-3",
        !inDrawer && "lg:grid-cols-4",
      )}
    >
      {facts.map((fact) => (
        <div key={fact.label}>
          <dt className="text-app-ink-muted text-sm">{fact.label}</dt>
          <dd className="text-app-ink mt-0.5 text-base font-medium">
            {fact.value ?? "-"}
          </dd>
        </div>
      ))}
    </dl>
  );
}
