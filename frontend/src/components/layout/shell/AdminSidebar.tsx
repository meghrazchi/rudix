"use client";

import { useState } from "react";
import { ArrowLeft, ChevronDown, Search } from "lucide-react";
import Link from "next/link";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { NavIcon } from "@/components/layout/shell/NavIcon";
import {
  SidebarLink,
  sidebarRowClass,
} from "@/components/layout/shell/SidebarLink";
import type { SidebarProps } from "@/components/layout/shell/UserSidebar";
import { Input } from "@/components/ui/Input";
import type { NavGroup } from "@/lib/navigation/definition";

/** Overview plus the eight task groups; the search also knows synonyms. */
export function AdminSidebar({
  navigation,
  collapsed = false,
  onNavigate,
}: Pick<SidebarProps, "navigation" | "collapsed" | "onNavigate">) {
  const t = useTranslations("nav.shell");
  const [query, setQuery] = useState("");
  const [toggled, setToggled] = useState<ReadonlySet<NavGroup>>(new Set());
  const { active, adminGroups } = navigation;
  const matches = query.trim() ? navigation.search(query, "admin") : null;

  // The group of the open page is open; with few groups all of them are.
  const isOpen = (group: NavGroup) =>
    (active?.group === group || adminGroups.length <= 3) !== toggled.has(group);

  function toggle(group: NavGroup) {
    const next = new Set(toggled);
    if (!next.delete(group)) next.add(group);
    setToggled(next);
  }

  return (
    <>
      <Link
        href="/chat"
        onClick={onNavigate}
        aria-label={collapsed ? t("backToChat") : undefined}
        title={collapsed ? t("backToChat") : undefined}
        className={clsx(sidebarRowClass(false, collapsed), "mb-2")}
      >
        <ArrowLeft aria-hidden="true" className="rtl-mirror h-4 w-4 shrink-0" />
        {collapsed ? null : t("backToChat")}
      </Link>
      {collapsed ? null : (
        <div className="relative mb-3">
          <Search
            aria-hidden="true"
            className="text-app-ink-subtle pointer-events-none absolute start-2.5 top-2.5 h-4 w-4"
          />
          <Input
            type="search"
            aria-label={t("adminSearch")}
            placeholder={t("adminSearch")}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className="ps-8"
          />
        </div>
      )}
      <nav
        aria-label={t("admin")}
        className="min-h-0 flex-1 space-y-0.5 overflow-y-auto"
      >
        {matches ? (
          matches.length > 0 ? (
            matches.map((item) => (
              <SidebarLink
                key={item.key}
                href={item.href}
                label={navigation.label(item.key)}
                icon={item.icon}
                active={active?.key === item.key}
                onNavigate={onNavigate}
              />
            ))
          ) : (
            <p
              role="status"
              className="text-app-ink-subtle px-2.5 py-2 text-sm"
            >
              {t("adminNoMatches", { query: query.trim() })}
            </p>
          )
        ) : (
          <>
            <SidebarLink
              href="/admin"
              label={navigation.label("adminOverview")}
              icon="overview"
              active={active?.key === "adminOverview"}
              collapsed={collapsed}
              onNavigate={onNavigate}
            />
            {adminGroups.map(({ group, items }) => {
              const icon =
                items[0].icon === "connectors" ? "sources" : items[0].icon;
              if (collapsed) {
                return (
                  <SidebarLink
                    key={group}
                    href={items[0].href}
                    label={navigation.groupLabel(group)}
                    icon={icon}
                    active={active?.group === group}
                    collapsed
                    onNavigate={onNavigate}
                  />
                );
              }
              const open = isOpen(group);
              return (
                <div key={group}>
                  <button
                    type="button"
                    aria-expanded={open}
                    onClick={() => toggle(group)}
                    className={clsx(sidebarRowClass(false), "text-app-ink")}
                  >
                    <NavIcon name={icon} />
                    <span className="flex-1 truncate text-start">
                      {navigation.groupLabel(group)}
                    </span>
                    <ChevronDown
                      aria-hidden="true"
                      className={clsx(
                        "h-3.5 w-3.5 transition-transform",
                        open && "rotate-180",
                      )}
                    />
                  </button>
                  {open ? (
                    <ul className="border-app-border ms-[18px] space-y-0.5 border-s ps-2">
                      {items.map((item) => (
                        <li key={item.key}>
                          <Link
                            href={item.href}
                            onClick={onNavigate}
                            aria-current={
                              active?.key === item.key ? "page" : undefined
                            }
                            className={clsx(
                              sidebarRowClass(active?.key === item.key),
                              "h-8",
                            )}
                          >
                            <span className="truncate">
                              {navigation.label(item.key)}
                            </span>
                          </Link>
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </div>
              );
            })}
          </>
        )}
      </nav>
    </>
  );
}
