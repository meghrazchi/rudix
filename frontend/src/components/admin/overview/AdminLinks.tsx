"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import type { Navigation } from "@/components/layout/shell/use-navigation";

/** Every admin page this person can open, by task, as short links. */
export function AdminLinks({ navigation }: { navigation: Navigation }) {
  const t = useTranslations("adminOverview.links");
  return (
    <section aria-labelledby="overview-links">
      <h2
        id="overview-links"
        className="text-app-ink mb-3 text-base font-semibold"
      >
        {t("title")}
      </h2>
      <div className="grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-3 lg:grid-cols-4">
        {navigation.adminGroups.map(({ group, items }) => (
          <div key={group} className="min-w-0">
            <h3
              id={`overview-links-${group}`}
              className="text-app-ink-subtle mb-1 text-sm"
            >
              {navigation.groupLabel(group)}
            </h3>
            <ul aria-labelledby={`overview-links-${group}`}>
              {items.map((item) => (
                <li key={item.key}>
                  <Link
                    href={item.href}
                    title={navigation.description(item.key)}
                    className="app-focus text-app-ink hover:text-app-accent block rounded py-1 text-sm hover:underline"
                  >
                    {navigation.label(item.key)}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </section>
  );
}
