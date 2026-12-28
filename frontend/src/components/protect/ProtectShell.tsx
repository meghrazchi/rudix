"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { ForbiddenState } from "@/components/states/ForbiddenState";
import { PageContainer } from "@/components/templates/PageContainer";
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

type ProtectPageKey = (typeof PROTECT_GROUPS)[number]["pages"][number][0];

/** Checks the permission for the whole area. */
export function ProtectShell({ children }: { children: ReactNode }) {
  const t = useTranslations("protect");
  const { hasPermission } = useEffectivePermissions();
  if (hasPermission("ai_security:view")) return <>{children}</>;
  return (
    <PageContainer>
      <ForbiddenState
        title={t("access.title")}
        description={t("access.description")}
      />
    </PageContainer>
  );
}

function ProtectNav({ current }: { current: ProtectPageKey }) {
  const t = useTranslations("protect.nav");
  return (
    <nav
      aria-label={t("label")}
      className="border-app-border flex flex-wrap gap-x-8 gap-y-3 border-b pb-3"
    >
      {PROTECT_GROUPS.map((group) => (
        <div key={group.key}>
          <p className="text-app-ink-subtle mb-1 text-xs font-medium">
            {t(group.key)}
          </p>
          <ul className="-ms-3 flex flex-wrap gap-1">
            {group.pages.map(([page, href]) => (
              <li key={page}>
                <Link
                  href={href}
                  aria-current={page === current ? "page" : undefined}
                  className={clsx(
                    "app-focus block rounded-lg px-3 py-1.5 text-sm font-medium",
                    page === current
                      ? "bg-app-accent-soft text-app-accent"
                      : "text-app-ink-muted hover:bg-app-muted",
                  )}
                >
                  {t(page)}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  );
}

/** One page of AI Protect: title and actions, the area's pages, content. */
export function ProtectPage({
  page,
  title,
  description,
  actions,
  children,
}: {
  page: ProtectPageKey;
  /** The name in the navigation is used when left out. */
  title?: string;
  description: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const t = useTranslations("protect.nav");
  return (
    <PageContainer>
      <PageHeader
        title={title ?? t(page)}
        description={description}
        actions={actions}
      />
      <ProtectNav current={page} />
      {children}
    </PageContainer>
  );
}
