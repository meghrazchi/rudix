import clsx from "clsx";

export type StateTone = "neutral" | "warning" | "danger";

const DOT: Record<Exclude<StateTone, "neutral">, string> = {
  warning: "bg-app-warning",
  danger: "bg-app-danger",
};

/** A state in plain words. Only a problem gets a coloured dot. */
export function StateText({
  label,
  tone = "neutral",
}: {
  label: string;
  tone?: StateTone;
}) {
  if (tone === "neutral") return <span>{label}</span>;
  return (
    <span className="text-app-ink inline-flex items-center gap-2">
      <span
        aria-hidden="true"
        className={clsx("h-2 w-2 shrink-0 rounded-full", DOT[tone])}
      />
      <span>{label}</span>
    </span>
  );
}
