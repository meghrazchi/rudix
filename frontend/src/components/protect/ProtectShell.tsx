"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { ForbiddenState } from "@/components/states/ForbiddenState";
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
      <header>
        <h1 className="text-2xl font-extrabold text-[#2a2640] lg:text-3xl">
          {t("title")}
        </h1>
        <p className="mt-1 max-w-3xl text-sm text-[#5f5b72]">
          {t("description")}
        </p>
      </header>
      <nav
        aria-label={t("nav.label")}
        className="flex flex-wrap gap-x-8 gap-y-3 border-b border-[#d7d4e8] pb-3"
      >
        {PROTECT_GROUPS.map((group) => (
          <div key={group.key}>
            <p className="mb-1 text-xs font-semibold text-[#5f5b72]">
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
                          ? "bg-[#ece8ff] text-[#3525cd]"
                          : "text-[#56536a] hover:bg-[#eceaf8]"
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
