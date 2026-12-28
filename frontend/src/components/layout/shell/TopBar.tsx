"use client";

import { Bell, CircleHelp, Menu, Search } from "lucide-react";
import { useTranslations } from "next-intl";

import {
  NotificationCenter,
  useNotificationUnreadCount,
} from "@/components/layout/NotificationCenter";
import { ProfileMenu } from "@/components/layout/ProfileMenu";
import { Breadcrumb } from "@/components/layout/shell/Breadcrumb";
import {
  HelpMenu,
  type HelpMenuProps,
} from "@/components/layout/shell/HelpMenu";
import type { Navigation } from "@/components/layout/shell/use-navigation";
import type { useTopBarMenus } from "@/components/layout/shell/use-top-bar-menus";
import { IconButton } from "@/components/ui/IconButton";
import type { AuthenticatedSession } from "@/lib/auth-session";

type TopBarProps = Omit<HelpMenuProps, "onClose"> & {
  navigation: Navigation;
  session: AuthenticatedSession;
  pageOwnsHeading: boolean;
  menus: ReturnType<typeof useTopBarMenus>;
  sidebarOpen: boolean;
  onOpenSidebar: () => void;
  onOpenSearch: () => void;
  onSignOut: () => void;
};

/** 56 px: where you are on one side, search and account on the other. */
export function TopBar({
  navigation,
  session,
  pageOwnsHeading,
  menus,
  sidebarOpen,
  onOpenSidebar,
  onOpenSearch,
  onSignOut,
  ...help
}: TopBarProps) {
  const t = useTranslations("appShell");
  const unread = useNotificationUnreadCount();
  const { openMenu, close, toggle } = menus;
  return (
    <header className="border-app-border flex h-14 shrink-0 items-center justify-between gap-3 border-b px-3 lg:px-8">
      <div className="flex min-w-0 items-center gap-2">
        <IconButton
          label={t("openMenu")}
          icon={<Menu aria-hidden="true" className="h-5 w-5" />}
          aria-expanded={sidebarOpen}
          aria-controls="mobile-sidebar"
          onClick={onOpenSidebar}
          className="lg:hidden"
        />
        <Breadcrumb navigation={navigation} pageOwnsHeading={pageOwnsHeading} />
      </div>
      <div className="flex shrink-0 items-center gap-1">
        <button
          type="button"
          onClick={onOpenSearch}
          className="app-focus border-app-border-control text-app-ink-subtle hover:bg-app-subtle me-1 inline-flex h-9 w-9 items-center justify-center gap-2 rounded-lg border text-sm md:w-72 md:justify-start md:px-3"
        >
          <Search aria-hidden="true" className="h-4 w-4 shrink-0" />
          <span className="sr-only">{t("openSearch")}</span>
          <span
            aria-hidden="true"
            className="hidden min-w-0 flex-1 truncate text-start md:block"
          >
            {t("searchKnowledgeBase")}
          </span>
          <kbd
            dir="ltr"
            aria-hidden="true"
            className="hidden text-xs whitespace-nowrap md:block"
          >
            ⌘/Ctrl K
          </kbd>
        </button>
        <div className="relative" data-menu="notifications">
          <IconButton
            label={
              unread > 0
                ? t("notificationsUnread", { count: unread })
                : t("notifications")
            }
            icon={
              <>
                <Bell aria-hidden="true" className="h-[18px] w-[18px]" />
                {unread > 0 ? (
                  <span
                    aria-hidden="true"
                    className="bg-app-danger text-app-on-accent absolute -end-0.5 -top-0.5 min-w-4 rounded-full px-1 text-center text-[11px] leading-4 font-semibold"
                  >
                    {unread > 99 ? "99+" : unread}
                  </span>
                ) : null}
              </>
            }
            aria-haspopup="menu"
            aria-expanded={openMenu === "notifications"}
            onClick={() => toggle("notifications")}
            className="relative"
          />
          <NotificationCenter
            isOpen={openMenu === "notifications"}
            onNavigate={close}
          />
        </div>
        <div className="relative" data-menu="help">
          <IconButton
            label={t("help")}
            icon={
              <CircleHelp aria-hidden="true" className="h-[18px] w-[18px]" />
            }
            aria-haspopup="menu"
            aria-expanded={openMenu === "help"}
            data-onboarding="help-button"
            onClick={() => toggle("help")}
          />
          {openMenu === "help" ? <HelpMenu {...help} onClose={close} /> : null}
        </div>
        <div data-menu="profile">
          <ProfileMenu
            session={session}
            showAdminConsole={navigation.hasAdminConsole}
            isOpen={openMenu === "profile"}
            onToggle={() => toggle("profile")}
            onClose={close}
            onSignOut={onSignOut}
          />
        </div>
      </div>
    </header>
  );
}
