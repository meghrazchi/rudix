"use client";

import { useRef } from "react";
import { PanelLeftClose, PanelLeftOpen, X } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { AdminSidebar } from "@/components/layout/shell/AdminSidebar";
import {
  UserSidebar,
  type SidebarProps,
} from "@/components/layout/shell/UserSidebar";
import { IconButton } from "@/components/ui/IconButton";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

function Brand({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <Link
      href="/chat"
      onClick={onNavigate}
      className="app-focus text-app-ink flex items-center gap-2 rounded px-1 text-lg font-semibold"
    >
      <Image src="/brand/rudix-mark.svg" alt="" width={22} height={22} />
      Rudix
    </Link>
  );
}

function SidebarBody(props: SidebarProps) {
  return props.navigation.active?.area === "admin" ? (
    <AdminSidebar {...props} />
  ) : (
    <UserSidebar {...props} />
  );
}

/** Fixed sidebar of wide screens, 264 px or icons only. */
export function DesktopSidebar({
  onToggle,
  ...props
}: SidebarProps & { onToggle: () => void }) {
  const t = useTranslations("appShell");
  const { collapsed } = props;
  const label = collapsed ? t("expandSidebar") : t("collapseSidebar");
  return (
    <aside
      className={clsx(
        "border-app-border bg-app-surface hidden shrink-0 flex-col border-e pb-3 lg:flex",
        collapsed ? "w-14 items-center px-2" : "w-[264px] px-3",
      )}
    >
      <div className="flex h-14 shrink-0 items-center justify-between">
        {collapsed ? null : <Brand />}
        <IconButton
          size="sm"
          label={label}
          icon={
            collapsed ? (
              <PanelLeftOpen
                aria-hidden="true"
                className="rtl-mirror h-4 w-4"
              />
            ) : (
              <PanelLeftClose
                aria-hidden="true"
                className="rtl-mirror h-4 w-4"
              />
            )
          }
          onClick={onToggle}
        />
      </div>
      <SidebarBody {...props} />
    </aside>
  );
}

/** The same sidebar as a drawer on small screens. */
export function MobileSidebar({
  onClose,
  ...props
}: Omit<SidebarProps, "collapsed" | "onNavigate"> & { onClose: () => void }) {
  const t = useTranslations("appShell");
  const panelRef = useRef<HTMLElement>(null);
  useOverlayFocus({ isOpen: true, containerRef: panelRef, onClose });
  return (
    <div className="bg-app-overlay fixed inset-0 z-40 lg:hidden">
      <div
        aria-hidden="true"
        data-testid="sidebar-backdrop"
        className="absolute inset-0"
        onClick={onClose}
      />
      <aside
        id="mobile-sidebar"
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={t("navigationMenu")}
        className="bg-app-surface relative flex h-full w-[min(300px,88vw)] flex-col px-3 pb-3"
      >
        <div className="flex h-14 shrink-0 items-center justify-between">
          <Brand onNavigate={onClose} />
          <IconButton
            size="sm"
            label={t("closeMenu")}
            data-overlay-autofocus="true"
            icon={<X aria-hidden="true" className="h-4 w-4" />}
            onClick={onClose}
          />
        </div>
        <SidebarBody {...props} onNavigate={onClose} />
      </aside>
    </div>
  );
}
