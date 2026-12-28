"use client";

import type { ComponentType } from "react";
import {
  Activity,
  BookOpen,
  BookText,
  FileText,
  History,
  Keyboard,
  LifeBuoy,
  ListChecks,
  type LucideProps,
} from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import {
  isExternalHref,
  resolveHelpMenuItems,
  type HelpMenuItem,
} from "@/lib/top-bar";

const ITEM_ICONS: Record<HelpMenuItem["id"], ComponentType<LucideProps>> = {
  docs: BookText,
  changelog: History,
  status: Activity,
  support: LifeBuoy,
  shortcuts: Keyboard,
  readme: FileText,
};

const ROW =
  "app-focus flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-start text-sm text-app-ink hover:bg-app-muted";
const ICON = "h-4 w-4 shrink-0 text-app-ink-subtle";

export type HelpMenuProps = {
  onClose: () => void;
  onOpenHelpCenter: () => void;
  onOpenShortcuts: () => void;
  onOpenChecklist: () => void;
};

export function HelpMenu({
  onClose,
  onOpenHelpCenter,
  onOpenShortcuts,
  onOpenChecklist,
}: HelpMenuProps) {
  const t = useTranslations("appShell");
  const tNav = useTranslations("navigation");
  function run(action: () => void) {
    onClose();
    action();
  }
  return (
    <div
      role="menu"
      aria-label={t("help")}
      className="border-app-border bg-app-surface absolute end-0 z-50 mt-2 w-60 rounded-lg border p-1.5 shadow-lg"
    >
      <button
        type="button"
        role="menuitem"
        data-menu-autofocus="true"
        onClick={() => run(onOpenHelpCenter)}
        className={ROW}
      >
        <BookOpen aria-hidden="true" className={ICON} />
        {t("helpCenter")}
      </button>
      <button
        type="button"
        role="menuitem"
        onClick={() => run(onOpenShortcuts)}
        className={ROW}
      >
        <Keyboard aria-hidden="true" className={ICON} />
        <span className="flex-1">{tNav("helpItems.shortcuts")}</span>
        <kbd className="border-app-border text-app-ink-subtle rounded border px-1.5 text-xs">
          ?
        </kbd>
      </button>
      <button
        type="button"
        role="menuitem"
        data-onboarding="checklist-trigger"
        onClick={() => run(onOpenChecklist)}
        className={ROW}
      >
        <ListChecks aria-hidden="true" className={ICON} />
        {tNav("gettingStarted")}
      </button>
      {resolveHelpMenuItems()
        .filter((item) => item.id !== "shortcuts")
        .map((item) => {
          const external = isExternalHref(item.href);
          const Icon = ITEM_ICONS[item.id];
          return (
            <Link
              key={item.id}
              href={item.href}
              role="menuitem"
              onClick={onClose}
              target={external ? "_blank" : undefined}
              rel={external ? "noreferrer noopener" : undefined}
              className={ROW}
            >
              <Icon aria-hidden="true" className={ICON} />
              {tNav(`helpItems.${item.id}`)}
            </Link>
          );
        })}
    </div>
  );
}
