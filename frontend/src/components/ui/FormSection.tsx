import type { ReactNode } from "react";

export type FormSectionProps = {
  title: string;
  description?: ReactNode;
  children: ReactNode;
};

/** Heading and help text on one side, fields on the other; one column on small screens. */
export function FormSection({
  title,
  description,
  children,
}: FormSectionProps) {
  return (
    <section className="border-app-border grid gap-6 border-b py-8 first:pt-0 last:border-b-0 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
      <div>
        <h2 className="text-app-ink text-base font-semibold">{title}</h2>
        {description ? (
          <p className="text-app-ink-muted mt-1 text-sm">{description}</p>
        ) : null}
      </div>
      <div className="max-w-xl space-y-5">{children}</div>
    </section>
  );
}
