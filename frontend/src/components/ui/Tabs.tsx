"use client";

import { useId, useRef, type KeyboardEvent, type ReactNode } from "react";
import clsx from "clsx";
import { useLocale } from "next-intl";

import { getLocaleDirection } from "@/i18n/direction";
import type { SupportedLocale } from "@/i18n/routing";
import { nextTabForKey } from "@/lib/tablist-keyboard";
import { useTabParam } from "@/components/ui/use-tab-param";

export type TabItem<T extends string = string> = {
  id: T;
  label: string;
  /** Optional number after the label. */
  count?: number;
  /** Rendered only while the tab is active, so inactive tabs load nothing. */
  content: ReactNode;
};

export type TabsProps<T extends string = string> = {
  /** Accessible name of the tab list. */
  label: string;
  tabs: readonly TabItem<T>[];
  /** Query parameter that holds the active tab. */
  param?: string;
  /** The content brings its own page padding (pages not converted yet). */
  fullBleed?: boolean;
};

/** URL-synced tabs with the WAI-ARIA keyboard model, right to left included. */
export function Tabs<T extends string>({
  label,
  tabs,
  param = "tab",
  fullBleed = false,
}: TabsProps<T>) {
  const ids = tabs.map((tab) => tab.id);
  const [active, select] = useTabParam(ids, param);
  const direction = getLocaleDirection(useLocale() as SupportedLocale);
  const baseId = useId();
  const listRef = useRef<HTMLDivElement>(null);
  const current = tabs.find((tab) => tab.id === active);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const next = nextTabForKey(ids, active, event.key, direction);
    if (next === null) return;
    event.preventDefault();
    select(next);
    listRef.current
      ?.querySelector<HTMLElement>(`[data-tab-id="${next}"]`)
      ?.focus();
  }

  if (!current) return null;

  return (
    <div>
      <div
        ref={listRef}
        role="tablist"
        aria-label={label}
        onKeyDown={onKeyDown}
        className={clsx(
          "hide-scrollbar border-app-border flex gap-6 overflow-x-auto border-b",
          fullBleed && "px-4 lg:px-8",
        )}
      >
        {tabs.map((tab) => {
          const isActive = tab.id === active;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              data-tab-id={tab.id}
              id={`${baseId}-tab-${tab.id}`}
              aria-selected={isActive}
              aria-controls={isActive ? `${baseId}-panel` : undefined}
              tabIndex={isActive ? 0 : -1}
              onClick={() => select(tab.id)}
              className={clsx(
                "app-focus -mb-px shrink-0 rounded-t border-b-2 py-2.5 text-sm font-medium whitespace-nowrap transition-colors",
                isActive
                  ? "border-app-accent text-app-accent"
                  : "text-app-ink-muted hover:text-app-ink border-transparent",
              )}
            >
              {tab.label}{" "}
              {tab.count === undefined ? null : (
                <span className="text-app-ink-subtle ms-0.5 font-normal">
                  {tab.count}
                </span>
              )}
            </button>
          );
        })}
      </div>
      <div
        role="tabpanel"
        id={`${baseId}-panel`}
        aria-labelledby={`${baseId}-tab-${current.id}`}
        className={fullBleed ? undefined : "pt-6"}
      >
        {current.content}
      </div>
    </div>
  );
}
