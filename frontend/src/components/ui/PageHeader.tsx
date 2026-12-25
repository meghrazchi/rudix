"use client";

import type { ReactNode } from "react";
import { ArrowLeft } from "lucide-react";
import Link from "next/link";

import { usePageHeading } from "@/components/ui/page-heading";

export type PageHeaderProps = {
  title: string;
  /** What the page is for, in one line. */
  description?: ReactNode;
  /** Status badge next to the title. */
  status?: ReactNode;
  /** One primary action, at most two secondary ones. */
  actions?: ReactNode;
  back?: { href: string; label: string };
};

/**
 * The page's single <h1>. While it is mounted the app shell shows the page
 * name in the top bar as text instead of a heading.
 */
export function PageHeader({
  title,
  description,
  status,
  actions,
  back,
}: PageHeaderProps) {
  usePageHeading();
  return (
    <header className="flex flex-wrap items-start justify-between gap-x-6 gap-y-4">
      <div className="min-w-0">
        {back ? (
          <Link
            href={back.href}
            className="app-focus text-app-ink-muted hover:text-app-ink mb-2 inline-flex items-center gap-1.5 rounded text-sm"
          >
            <ArrowLeft aria-hidden="true" className="rtl-mirror h-4 w-4" />
            {back.label}
          </Link>
        ) : null}
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-app-ink text-[22px] leading-8 font-semibold">
            {title}
          </h1>
          {status}
        </div>
        {description ? (
          <p className="text-app-ink-muted mt-1 max-w-2xl text-sm">
            {description}
          </p>
        ) : null}
      </div>
      {actions ? (
        <div className="flex flex-wrap items-center gap-2">{actions}</div>
      ) : null}
    </header>
  );
}
