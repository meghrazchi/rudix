"use client";

import type { ReactNode } from "react";

import clsx from "clsx";
import Link from "next/link";

const ITEM_CLASS =
  "app-focus flex w-full items-center gap-2.5 rounded-md px-3 py-2 text-start text-sm hover:bg-app-subtle disabled:cursor-not-allowed disabled:opacity-50 [&>svg]:h-4 [&>svg]:w-4 [&>svg]:shrink-0";

/** One entry of a menu of actions inside a `Popover`. */
export function MenuItem({
  icon,
  label,
  href,
  disabled,
  danger = false,
  onClick,
}: {
  /** Decorative lucide icon with aria-hidden. */
  icon: ReactNode;
  label: string;
  /** Renders a link instead of a button. */
  href?: string;
  disabled?: boolean;
  danger?: boolean;
  onClick?: () => void;
}) {
  const className = clsx(
    ITEM_CLASS,
    danger ? "text-app-danger" : "text-app-ink",
  );
  if (href) {
    return (
      <Link href={href} className={className}>
        {icon}
        {label}
      </Link>
    );
  }
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={className}
    >
      {icon}
      {label}
    </button>
  );
}
