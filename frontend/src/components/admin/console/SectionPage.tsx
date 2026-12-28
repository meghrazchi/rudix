import type { ReactNode } from "react";

/** Page padding around a former settings section. */
export function SectionPage({ children }: { children: ReactNode }) {
  return (
    <div className="mx-auto w-full max-w-[1400px] space-y-6 px-4 py-6 lg:px-8">
      {children}
    </div>
  );
}
