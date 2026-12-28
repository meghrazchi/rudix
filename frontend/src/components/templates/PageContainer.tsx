import type { ReactNode } from "react";
import clsx from "clsx";

export type PageContainerProps = {
  /** "wide" 1280 px for lists and dashboards, "narrow" 880 px for forms. */
  width?: "wide" | "narrow";
  children: ReactNode;
};

/** Page padding and width; every template sits in one. */
export function PageContainer({
  width = "wide",
  children,
}: PageContainerProps) {
  return (
    <div
      className={clsx(
        "mx-auto w-full space-y-6 px-4 py-6 lg:px-8",
        width === "wide" ? "max-w-7xl" : "max-w-[880px]",
      )}
    >
      {children}
    </div>
  );
}
