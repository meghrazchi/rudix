"use client";

/** Placeholder of an answer until its first words arrive. */
export function ChatResponseLoadingState({ label }: { label: string }) {
  return (
    <article className="w-full min-w-0">
      <p className="text-app-ink-muted flex items-center gap-2 text-sm">
        <span
          aria-hidden="true"
          className="bg-app-accent h-2 w-2 animate-pulse rounded-full motion-reduce:animate-none"
        />
        {label}
      </p>
      <div aria-hidden="true" className="mt-4 space-y-2.5">
        <div className="bg-app-muted h-3 w-3/4 animate-pulse rounded motion-reduce:animate-none" />
        <div className="bg-app-muted h-3 w-5/6 animate-pulse rounded motion-reduce:animate-none" />
        <div className="bg-app-muted h-3 w-1/2 animate-pulse rounded motion-reduce:animate-none" />
      </div>
    </article>
  );
}
