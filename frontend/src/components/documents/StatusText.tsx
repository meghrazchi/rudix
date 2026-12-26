import clsx from "clsx";

export type StatusTextTone = "neutral" | "warning" | "danger";

/** A state in words. Only a problem gets a coloured dot next to its word. */
export function StatusText({
  label,
  tone = "neutral",
}: {
  label: string;
  tone?: StatusTextTone;
}) {
  if (tone === "neutral") {
    return <span className="text-app-ink-muted text-sm">{label}</span>;
  }
  return (
    <span className="text-app-ink inline-flex items-center gap-1.5 text-sm">
      <span
        aria-hidden="true"
        className={clsx(
          "h-1.5 w-1.5 shrink-0 rounded-full",
          tone === "danger" ? "bg-app-danger" : "bg-app-warning",
        )}
      />
      {label}
    </span>
  );
}
