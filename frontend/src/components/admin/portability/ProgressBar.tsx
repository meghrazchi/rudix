export function ProgressBar({
  value,
  max,
  label,
}: {
  value: number;
  max: number;
  label: string;
}) {
  const percent = max > 0 ? Math.min(100, Math.round((value / max) * 100)) : 0;
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent}
      className="bg-app-muted h-2 w-full overflow-hidden rounded-full"
    >
      <div className="bg-app-accent h-full" style={{ width: `${percent}%` }} />
    </div>
  );
}
