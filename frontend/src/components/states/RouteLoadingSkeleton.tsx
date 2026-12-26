import { SkeletonBlock } from "@/components/states/SkeletonBlock";

/**
 * Shown by `loading.tsx` while a route segment streams in: a page header and
 * two cards, inside the existing app shell.
 */
export function RouteLoadingSkeleton() {
  return (
    <div className="space-y-6 p-4 lg:p-8">
      <div aria-hidden="true" className="space-y-3">
        <div className="bg-app-muted h-7 w-56 animate-pulse rounded-md" />
        <div className="bg-app-muted h-3 w-80 max-w-full animate-pulse rounded-full" />
      </div>
      <SkeletonBlock rows={4} />
      <SkeletonBlock rows={5} />
    </div>
  );
}
