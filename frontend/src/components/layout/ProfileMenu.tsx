"use client";

import { LogOut, ShieldCheck, User } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useQuery } from "@tanstack/react-query";

import type { AuthenticatedSession } from "@/lib/auth-session";
import { getMe, getProfileCapabilities } from "@/lib/api/profile";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function profileDisplayName(session: AuthenticatedSession): string {
  if (session.email && session.email.includes("@")) {
    return session.email.split("@")[0];
  }
  return session.email ?? session.userId;
}

function profileInitials(displayName: string): string {
  const parts = displayName
    .split(/[\s._-]+/)
    .map((part) => part.trim())
    .filter((part) => part.length > 0);

  if (parts.length === 0) return "U";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
}

function useRoleLabel() {
  const t = useTranslations("appShell.roles");
  return function roleLabel(role: AuthenticatedSession["role"]): string {
    if (role === "owner") return t("owner");
    if (role === "admin") return t("admin");
    if (role === "member") return t("member");
    if (role === "reviewer") return t("reviewer");
    if (role === "developer") return t("developer");
    if (role === "security_admin") return t("securityAdmin");
    if (role === "billing_admin") return t("billingAdmin");
    return t("viewer");
  };
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const ROW =
  "app-focus flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-start text-sm text-app-ink hover:bg-app-muted";
const ICON = "h-4 w-4 shrink-0 text-app-ink-subtle";

type ProfileMenuProps = {
  session: AuthenticatedSession;
  /** The person can open at least one page of the admin console. */
  showAdminConsole: boolean;
  isOpen: boolean;
  onToggle: () => void;
  onClose: () => void;
  onSignOut: () => void;
};

export function ProfileMenu({
  session,
  showAdminConsole,
  isOpen,
  onToggle,
  onClose,
  onSignOut,
}: ProfileMenuProps) {
  const t = useTranslations("appShell");
  const tNav = useTranslations("nav");
  const tAuth = useTranslations("auth");
  const getRoleLabel = useRoleLabel();

  const profileCapabilities = getProfileCapabilities();
  const meQuery = useQuery({
    queryKey: ["profile", "me"],
    queryFn: getMe,
    enabled: profileCapabilities.meEnabled,
    staleTime: Infinity,
    retry: false,
  });

  const avatarUrl = meQuery.data?.avatarUrl ?? null;
  const displayName = meQuery.data?.name
    ? meQuery.data.name
    : profileDisplayName(session);

  return (
    <div className="relative">
      <button
        type="button"
        onClick={onToggle}
        aria-haspopup="menu"
        aria-expanded={isOpen}
        className="app-focus border-app-border bg-app-surface ms-1 inline-flex h-8 w-8 cursor-pointer items-center justify-center overflow-hidden rounded-full border"
      >
        {avatarUrl ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={avatarUrl}
            alt={displayName}
            className="h-full w-full object-cover"
          />
        ) : (
          <span className="text-app-accent text-xs font-semibold">
            {profileInitials(displayName)}
          </span>
        )}
        {/* Visible initials plus a hidden label: the name contains the visible text. */}
        <span className="sr-only">{` ${t("profileMenu")}`}</span>
      </button>

      {isOpen ? (
        <div
          role="menu"
          aria-label={t("profileMenuPanel")}
          className="border-app-border bg-app-surface absolute end-0 z-50 mt-2 w-[min(288px,calc(100vw-1.5rem))] rounded-lg border p-1.5 shadow-lg"
        >
          <div className="border-app-border text-app-ink-muted mb-1.5 border-b px-2.5 pt-1.5 pb-3 text-sm">
            <p className="text-app-ink truncate font-medium">{displayName}</p>
            <p className="truncate">{session.email ?? session.userId}</p>
            <p className="mt-1 truncate">
              {session.organizationName ??
                session.organizationId ??
                t("unassigned")}
              {", "}
              {getRoleLabel(session.role)}
            </p>
          </div>
          <Link
            href="/user/profile"
            role="menuitem"
            data-menu-autofocus="true"
            onClick={onClose}
            className={ROW}
          >
            <User className={ICON} aria-hidden />
            {tNav("items.profile.label")}
          </Link>
          {showAdminConsole ? (
            <Link
              href="/admin"
              role="menuitem"
              onClick={onClose}
              className={ROW}
            >
              <ShieldCheck className={ICON} aria-hidden />
              {tNav("shell.adminConsole")}
            </Link>
          ) : null}
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              onClose();
              onSignOut();
            }}
            className={ROW}
          >
            <LogOut className={ICON} aria-hidden />
            {tAuth("signOut")}
          </button>
        </div>
      ) : null}
    </div>
  );
}
