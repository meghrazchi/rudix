import Link from "next/link";
import { useTranslations } from "next-intl";

import type { Navigation } from "@/components/layout/shell/use-navigation";

/**
 * Where the page sits. The page name is the <h1> until a PageHeader takes that
 * role; it looks the same either way.
 */
export function Breadcrumb({
  navigation,
  pageOwnsHeading,
}: {
  navigation: Navigation;
  pageOwnsHeading: boolean;
}) {
  const t = useTranslations("nav.shell");
  const { active } = navigation;
  const parents: { label: string; href?: string }[] = [];
  if (active?.area === "admin" && active.key !== "adminOverview") {
    parents.push({ label: t("adminConsole"), href: "/admin" });
    if (!active.hidden) {
      parents.push({ label: navigation.groupLabel(active.group) });
    }
  } else if (
    active &&
    navigation.userGroups.some(
      ({ group, items }) => group === active.group && items.length > 1,
    )
  ) {
    parents.push({ label: navigation.groupLabel(active.group) });
  }
  const Title = pageOwnsHeading ? "p" : "h1";
  return (
    <div className="flex min-w-0 items-center gap-2 text-sm">
      {parents.length > 0 ? (
        <nav aria-label={t("breadcrumb")} className="hidden md:block">
          <ol className="text-app-ink-subtle flex items-center gap-2 whitespace-nowrap">
            {parents.map((parent) => (
              <li key={parent.label} className="flex items-center gap-2">
                {parent.href ? (
                  <Link
                    href={parent.href}
                    className="app-focus hover:text-app-ink rounded"
                  >
                    {parent.label}
                  </Link>
                ) : (
                  parent.label
                )}
                <span aria-hidden="true">/</span>
              </li>
            ))}
          </ol>
        </nav>
      ) : null}
      <Title className="text-app-ink truncate font-medium">
        {active ? navigation.label(active.key) : "Rudix"}
      </Title>
    </div>
  );
}
