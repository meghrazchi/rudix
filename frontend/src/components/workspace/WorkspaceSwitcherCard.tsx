"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeftRight,
  Building2,
  ChevronsUpDown,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import {
  getOrganizationCapabilities,
  getOrganizationProfile,
} from "@/lib/api/organization";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { isAdminLikeRole } from "@/lib/top-bar";
import {
  buildSwitchWorkspaceUrl,
  orgAvatarColor,
  orgInitials,
  orgPlanLabel,
  roleDisplayLabel,
} from "@/lib/workspace";

const ROW =
  "app-focus flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm text-app-ink hover:bg-app-muted";
const ICON = "h-4 w-4 shrink-0 text-app-ink-subtle";

type WorkspaceSwitcherCardProps = {
  session: AuthenticatedSession;
};

function isForbiddenOrMissing(error: unknown): boolean {
  if (isApiClientError(error)) {
    return error.status === 403 || error.status === 404 || error.status === 410;
  }
  return false;
}

export function WorkspaceSwitcherCard({ session }: WorkspaceSwitcherCardProps) {
  const t = useTranslations("workspaceSwitcher");
  const tRoles = useTranslations("appShell.roles");
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const pathname = usePathname();

  const isAdmin = isAdminLikeRole(session.role);
  const orgName = session.organizationName ?? session.organizationId ?? null;
  const initials = orgInitials(orgName ?? "");
  const colors = useMemo(() => orgAvatarColor(orgName ?? ""), [orgName]);

  const capabilities = useMemo(() => getOrganizationCapabilities(), []);

  const profileQuery = useQuery({
    queryKey: ["organization", "profile"],
    queryFn: getOrganizationProfile,
    enabled: capabilities.profileEnabled,
    staleTime: 5 * 60_000,
    retry: false,
  });

  const planLabel = orgPlanLabel(profileQuery.data?.plan ?? null);

  const isForbiddenOrg =
    profileQuery.isError && isForbiddenOrMissing(profileQuery.error);

  const switchUrl = useMemo(
    () => buildSwitchWorkspaceUrl(pathname),
    [pathname],
  );

  useEffect(() => {
    if (!open) return;

    function onPointerDown(event: PointerEvent) {
      if (!containerRef.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    }

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
    }

    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);

    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  if (!session.organizationId) {
    return (
      <div className="bg-app-warning-soft mt-2 rounded-lg p-3 text-sm">
        <p className="text-app-ink flex items-center gap-2 font-medium">
          <TriangleAlert
            aria-hidden="true"
            className="text-app-warning h-4 w-4 shrink-0"
          />
          {t("noWorkspace")}
        </p>
        <p className="text-app-ink-muted mt-1">{t("noWorkspaceDescription")}</p>
        <Button href="/organization-onboarding" size="sm" className="mt-2">
          {t("setUpWorkspace")}
        </Button>
      </div>
    );
  }

  return (
    <div className="relative" ref={containerRef}>
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-haspopup="menu"
        aria-expanded={open}
        className="app-focus hover:bg-app-muted flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-start"
      >
        <span
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-xs font-semibold"
          style={{ backgroundColor: colors.bg, color: colors.text }}
          aria-hidden
        >
          {initials}
        </span>
        <span className="min-w-0 flex-1">
          <span className="text-app-ink block truncate text-sm font-medium">
            {orgName}
          </span>
          <span className="text-app-ink-subtle flex items-center gap-1.5 text-[13px]">
            <span className="truncate">
              {tRoles.has(session.role)
                ? tRoles(session.role)
                : roleDisplayLabel(session.role)}
            </span>
            {planLabel ? <Badge tone="accent">{planLabel}</Badge> : null}
            {isForbiddenOrg ? (
              <TriangleAlert
                role="img"
                aria-label={t("accessIssue")}
                className="text-app-warning h-3.5 w-3.5 shrink-0"
              />
            ) : null}
          </span>
          <span className="sr-only">{t("openMenuHint")}</span>
        </span>
        <ChevronsUpDown
          aria-hidden="true"
          className="text-app-ink-subtle h-3.5 w-3.5 shrink-0"
        />
      </button>

      {open ? (
        <div
          role="menu"
          aria-label={t("menuAriaLabel")}
          className="border-app-border bg-app-surface absolute inset-x-0 bottom-full z-50 mb-1 rounded-lg border p-1.5 shadow-lg"
        >
          <div className="border-app-border text-app-ink-subtle mb-1.5 border-b px-2.5 pt-1 pb-2.5 text-[13px]">
            <p>{t("currentWorkspace")}</p>
            <p className="text-app-ink truncate text-sm font-medium">
              {orgName}
            </p>
            {isForbiddenOrg ? (
              <p className="text-app-warning mt-1">
                {getApiErrorMessage(profileQuery.error) ||
                  t("accessIssueDetected")}
              </p>
            ) : null}
          </div>
          {isAdmin ? (
            <>
              <Link
                href="/admin/organization"
                role="menuitem"
                onClick={() => setOpen(false)}
                className={ROW}
              >
                <Building2 aria-hidden="true" className={ICON} />
                {t("organizationSettings")}
              </Link>
              <Link
                href="/admin/security/policy"
                role="menuitem"
                onClick={() => setOpen(false)}
                className={ROW}
              >
                <ShieldCheck aria-hidden="true" className={ICON} />
                {t("securitySettings")}
              </Link>
            </>
          ) : null}
          <Link
            href={switchUrl}
            role="menuitem"
            onClick={() => setOpen(false)}
            className={ROW}
          >
            <ArrowLeftRight aria-hidden="true" className={ICON} />
            {t("signInAnotherWorkspace")}
          </Link>
        </div>
      ) : null}
    </div>
  );
}
