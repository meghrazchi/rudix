"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { ForbiddenState } from "@/components/states/ForbiddenState";
import { PageHeader } from "@/components/ui/PageHeader";
import { useEffectivePermissions } from "@/lib/use-permissions";

export const PROTECT_GROUPS = [
  {
    key: "aiSecurity",
    pages: [
      ["agentInsights", "/protect"],
      ["issues", "/protect/issues"],
      ["policies", "/protect/policies"],
    ],
  },
  {
    key: "sensitiveContent",
    pages: [
      ["contentInsights", "/protect/content"],
      ["findings", "/protect/findings"],
      ["scanPolicies", "/protect/scan-policies"],
      ["detectors", "/protect/detectors"],
    ],
  },
  { key: "setup", pages: [["settings", "/protect/settings"]] },
] as const;

/** Heading, sub-navigation, and access check around every Protect page. */
export function ProtectShell({ children }: { children: ReactNode }) {
  const t = useTranslations("protect");
  const pathname = usePathname();
  const { hasPermission } = useEffectivePermissions();

  if (!hasPermission("ai_security:view")) {
    return (
      <section className="px-4 py-5 lg:px-8 lg:py-8">
        <ForbiddenState
          title={t("access.title")}
          description={t("access.description")}
        />
      </section>
    );
  }
  return (
    <section className="space-y-6 px-4 py-5 lg:px-8 lg:py-8">
      <PageHeader title={t("title")} description={t("description")} />
      <nav
        aria-label={t("nav.label")}
        className="border-app-border flex flex-wrap gap-x-8 gap-y-3 border-b pb-3"
      >
        {PROTECT_GROUPS.map((group) => (
          <div key={group.key}>
            <p className="text-app-ink-muted mb-1 text-xs font-semibold">
              {t(`nav.${group.key}`)}
            </p>
            <ul className="flex flex-wrap gap-1">
              {group.pages.map(([page, href]) => {
                const active =
                  pathname === href ||
                  (href !== "/protect" && pathname.startsWith(`${href}/`));
                return (
                  <li key={page}>
                    <Link
                      href={href}
                      aria-current={active ? "page" : undefined}
                      className={`block rounded-lg px-3 py-1.5 text-sm font-semibold ${
                        active
                          ? "bg-app-accent-soft text-app-accent"
                          : "text-app-ink-muted hover:bg-app-muted"
                      }`}
                    >
                      {t(`nav.${page}`)}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>
      {children}
    </section>
  );
}
