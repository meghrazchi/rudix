"use client";

import { Suspense, lazy, useEffect, useMemo } from "react";
import Image from "next/image";
import { usePathname, useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { AppShell } from "@/components/layout/AppShell";
import { StepUpHost } from "@/lib/auth/use-step-up";
import { resolveProtectedRouteRedirect } from "@/lib/navigation/access";
import { addFrontendBreadcrumb } from "@/lib/observability";
import { useAuthSession } from "@/lib/use-auth-session";
import { useEffectivePermissions } from "@/lib/use-permissions";

// 0.9.0 (R09-02): grace-period reminder, loaded apart from the shell chunk.
const MfaEnrolmentBanner = lazy(
  () => import("@/components/layout/MfaEnrolmentBanner"),
);

// 1.9.0 (R19-10): AI activity monitoring notice for every member.
const MonitoringNotice = lazy(
  () => import("@/components/protect/MonitoringNotice"),
);

type ProtectedAppLayoutProps = {
  children: React.ReactNode;
};

function FullScreenStatus({
  title,
  subtitle,
}: {
  title: string;
  subtitle: string;
}) {
  return (
    <div className="bg-app-canvas flex min-h-screen items-center justify-center px-6 text-center">
      <div className="max-w-md">
        <Image
          src="/brand/rudix-mark.svg"
          alt="Rudix"
          width={32}
          height={32}
          className="mx-auto mb-4 h-8 w-8"
        />
        <h1 className="text-app-ink mb-1 text-lg font-semibold">{title}</h1>
        <p className="text-app-ink-muted text-sm">{subtitle}</p>
      </div>
    </div>
  );
}

export function ProtectedAppLayout({ children }: ProtectedAppLayoutProps) {
  const t = useTranslations("appShell");
  const router = useRouter();
  const pathname = usePathname();
  const { state, signOut, boundaryEvent } = useAuthSession();

  const { permissions, isLoading: permissionsLoading } =
    useEffectivePermissions();

  const redirectTarget = useMemo(() => {
    if (
      state.status !== "loading" &&
      !state.session &&
      boundaryEvent?.redirectTo
    ) {
      return boundaryEvent.redirectTo;
    }
    return resolveProtectedRouteRedirect(pathname, state, permissions);
  }, [boundaryEvent?.redirectTo, pathname, permissions, state]);
  // A custom role can hold more than its base role: wait for the real answer
  // before sending someone away.
  const undecided =
    Boolean(redirectTarget && state.session) && permissionsLoading;
  const sessionRole = state.session?.role ?? null;

  useEffect(() => {
    if (!redirectTarget || undecided) {
      return;
    }
    router.replace(redirectTarget);
  }, [redirectTarget, router, undecided]);

  useEffect(() => {
    if (state.status !== "authenticated" || !sessionRole || !pathname) {
      return;
    }

    addFrontendBreadcrumb({
      category: "route.transition",
      message: "Navigated within authenticated workspace",
      level: "info",
      data: {
        route: pathname,
        role: sessionRole,
      },
    });
  }, [pathname, sessionRole, state.status]);

  if (state.status === "loading" || undecided) {
    return (
      <FullScreenStatus
        title={t("loadingSession")}
        subtitle={t("loadingSessionDescription")}
      />
    );
  }

  if (redirectTarget) {
    return (
      <FullScreenStatus
        title={t("redirecting")}
        subtitle={t("redirectingDescription")}
      />
    );
  }

  if (!state.session) {
    return (
      <FullScreenStatus
        title={t("sessionRequired")}
        subtitle={t("sessionRequiredDescription")}
      />
    );
  }

  return (
    <AppShell
      session={state.session}
      permissions={permissions}
      onSignOut={() => {
        void signOut().finally(() => {
          router.replace("/login?reason=signed_out");
        });
      }}
    >
      <Suspense fallback={null}>
        <MfaEnrolmentBanner />
        <MonitoringNotice organizationId={state.session.organizationId} />
      </Suspense>
      <StepUpHost />
      {children}
    </AppShell>
  );
}
