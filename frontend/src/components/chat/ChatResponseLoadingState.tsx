"use client";

/** One line that says what happens now; read out when it changes. */
export function StatusLine({
  label,
  className = "",
}: {
  label: string | null;
  className?: string;
}) {
  return (
    <p
      role="status"
      className={`text-app-ink-muted flex items-center gap-2 text-sm ${className}`}
    >
      <span
        aria-hidden="true"
        className="bg-app-accent h-2 w-2 animate-pulse rounded-full motion-reduce:animate-none"
      />
      {label}
    </p>
  );
}

/** Placeholder of an answer until its first words arrive. */
export function ChatResponseLoadingState({
  label,
  note = null,
}: {
  label: string;
  /** Said in addition when it takes long. */
  note?: string | null;
}) {
  return (
    <article className="w-full min-w-0">
      <StatusLine label={label} />
      <p role="status" className="text-app-ink-muted ps-4 text-sm">
        {note}
      </p>
      <div aria-hidden="true" className="mt-4 space-y-2.5">
        <div className="bg-app-muted h-3 w-3/4 animate-pulse rounded motion-reduce:animate-none" />
        <div className="bg-app-muted h-3 w-5/6 animate-pulse rounded motion-reduce:animate-none" />
        <div className="bg-app-muted h-3 w-1/2 animate-pulse rounded motion-reduce:animate-none" />
      </div>
    </article>
  );
}
