import Link from "next/link";
import clsx from "clsx";

import { NavIcon } from "@/components/layout/shell/NavIcon";
import type { NavIconName } from "@/lib/navigation/icon-names";

/** Look of every row in both sidebars. */
export function sidebarRowClass(active: boolean, collapsed = false): string {
  return clsx(
    "app-focus flex h-9 items-center gap-2.5 rounded-lg text-sm transition-colors",
    collapsed ? "w-9 justify-center" : "w-full px-2.5",
    active
      ? "bg-app-accent-soft text-app-accent font-medium"
      : "text-app-ink-muted hover:bg-app-muted hover:text-app-ink",
  );
}

export type SidebarLinkProps = {
  href: string;
  label: string;
  icon: NavIconName;
  active: boolean;
  /** Icon only; the label stays as tooltip and accessible name. */
  collapsed?: boolean;
  onNavigate?: () => void;
  /** Anchor of the onboarding tour. */
  tourId?: string;
};

export function SidebarLink({
  href,
  label,
  icon,
  active,
  collapsed = false,
  onNavigate,
  tourId,
}: SidebarLinkProps) {
  return (
    <Link
      href={href}
      onClick={onNavigate}
      title={collapsed ? label : undefined}
      aria-label={collapsed ? label : undefined}
      aria-current={active ? "page" : undefined}
      data-onboarding={tourId}
      className={sidebarRowClass(active, collapsed)}
    >
      <NavIcon name={icon} />
      {collapsed ? null : <span className="truncate">{label}</span>}
    </Link>
  );
}
