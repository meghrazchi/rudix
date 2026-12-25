"use client";

import { CircleHelp, ListChecks, Plus } from "lucide-react";
import Link from "next/link";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { WorkspaceSwitcherCard } from "@/components/workspace/WorkspaceSwitcherCard";
import { ConnectedSources } from "@/components/layout/shell/ConnectedSources";
import { RecentChats } from "@/components/layout/shell/RecentChats";
import {
  SidebarLink,
  sidebarRowClass,
} from "@/components/layout/shell/SidebarLink";
import type { Navigation } from "@/components/layout/shell/use-navigation";
import { buttonClass } from "@/components/ui/Button";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { announceNewChat } from "@/lib/chat/new-chat";

export type SidebarProps = {
  navigation: Navigation;
  session: AuthenticatedSession;
  collapsed?: boolean;
  onNavigate?: () => void;
  onOpenHelp: () => void;
  /** Given while the first steps are not finished or dismissed. */
  onOpenChecklist?: () => void;
};

/** Order: new chat, chat, connected sources, the other areas, recent chats. */
export function UserSidebar({
  navigation,
  session,
  collapsed = false,
  onNavigate,
  onOpenHelp,
  onOpenChecklist,
}: SidebarProps) {
  const t = useTranslations("nav.shell");
  const tHelp = useTranslations("navigation");
  const canChat = navigation.items.some((item) => item.key === "chat");
  const canManageSources = navigation.items.some(
    (item) => item.key === "manageConnectors",
  );
  return (
    <>
      {canChat ? (
        <Link
          href="/chat"
          onClick={() => {
            announceNewChat();
            onNavigate?.();
          }}
          aria-label={collapsed ? t("newChat") : undefined}
          title={collapsed ? t("newChat") : undefined}
          className={clsx(
            buttonClass("primary"),
            "mb-3",
            collapsed ? "w-9 px-0" : "w-full",
          )}
        >
          <Plus aria-hidden="true" className="h-4 w-4" />
          {collapsed ? null : t("newChat")}
        </Link>
      ) : null}
      <div className="min-h-0 flex-1 overflow-y-auto">
        <nav aria-label={t("primary")} className="space-y-0.5">
          {navigation.userGroups.map(({ group, items }) => (
            <div key={group}>
              <SidebarLink
                href={items[0].href}
                label={navigation.groupLabel(group)}
                icon={items[0].icon}
                active={
                  navigation.active?.area === "user" &&
                  navigation.active.group === group
                }
                collapsed={collapsed}
                onNavigate={onNavigate}
                tourId={`nav-${group === "library" ? "documents" : group}`}
              />
              {group === "connectors" && !collapsed ? (
                <ConnectedSources
                  canManage={canManageSources}
                  onNavigate={onNavigate}
                />
              ) : null}
            </div>
          ))}
        </nav>
        {canChat && !collapsed ? <RecentChats onNavigate={onNavigate} /> : null}
      </div>
      <div className="border-app-border mt-2 space-y-0.5 border-t pt-2">
        {onOpenChecklist && !collapsed ? (
          <button
            type="button"
            data-onboarding="checklist-trigger"
            onClick={() => {
              onNavigate?.();
              onOpenChecklist();
            }}
            className={sidebarRowClass(false, false)}
          >
            <ListChecks
              aria-hidden="true"
              className="h-4 w-4 shrink-0"
              strokeWidth={1.9}
            />
            {tHelp("gettingStarted")}
          </button>
        ) : null}
        {navigation.hasAdminConsole ? (
          <SidebarLink
            href="/admin"
            label={t("adminConsole")}
            icon="security"
            active={false}
            collapsed={collapsed}
            onNavigate={onNavigate}
            tourId="nav-settings"
          />
        ) : null}
        <button
          type="button"
          onClick={() => {
            onNavigate?.();
            onOpenHelp();
          }}
          aria-label={collapsed ? t("help") : undefined}
          title={collapsed ? t("help") : undefined}
          className={sidebarRowClass(false, collapsed)}
        >
          <CircleHelp
            aria-hidden="true"
            className="h-4 w-4 shrink-0"
            strokeWidth={1.9}
          />
          {collapsed ? null : t("help")}
        </button>
        {collapsed ? null : <WorkspaceSwitcherCard session={session} />}
      </div>
    </>
  );
}
