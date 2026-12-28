import type { ReactNode } from "react";
import Link from "next/link";

/** Leads from a report to the page where the work is done. */
export function ReportLink({
  href,
  children,
}: {
  href: string;
  children: ReactNode;
}) {
  return (
    <Link
      href={href}
      className="app-focus text-app-accent rounded text-sm font-medium hover:underline"
    >
      {children}
    </Link>
  );
}
