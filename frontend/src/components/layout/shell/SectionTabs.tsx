import Link from "next/link";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import type { Navigation } from "@/components/layout/shell/use-navigation";

/** Pages of a user area with more than one page, for example Library. */
export function SectionTabs({ navigation }: { navigation: Navigation }) {
  const t = useTranslations("nav.shell");
  const { active, userGroups } = navigation;
  const section = userGroups.find(
    ({ group, items }) => active?.group === group && items.length > 1,
  );
  if (!section) return null;
  return (
    <nav
      aria-label={t("section", {
        section: navigation.groupLabel(section.group),
      })}
      className="border-app-border hide-scrollbar flex shrink-0 gap-6 overflow-x-auto border-b px-4 lg:px-8"
    >
      {section.items.map((item) => (
        <Link
          key={item.key}
          href={item.href}
          aria-current={item.key === active?.key ? "page" : undefined}
          className={clsx(
            "app-focus -mb-px shrink-0 rounded-t border-b-2 py-2.5 text-sm font-medium whitespace-nowrap",
            item.key === active?.key
              ? "border-app-accent text-app-accent"
              : "text-app-ink-muted hover:text-app-ink border-transparent",
          )}
        >
          {navigation.label(item.key)}
        </Link>
      ))}
    </nav>
  );
}
