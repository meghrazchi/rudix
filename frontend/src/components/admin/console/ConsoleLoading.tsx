import { SkeletonBlock } from "@/components/states/SkeletonBlock";

/** Shown while the code of an admin tab loads. */
export function ConsoleLoading() {
  return (
    <div className="px-4 py-6 lg:px-8">
      <SkeletonBlock rows={6} />
    </div>
  );
}
