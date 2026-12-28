"use client";

import { useMemo } from "react";
import { useTranslations } from "next-intl";
import dynamic from "next/dynamic";

import { Section } from "@/components/admin/kit/Section";
import { SignInRules } from "@/components/admin/security/PolicyForm";
import { SignInDetails } from "@/components/admin/security/SignInDetails";
import { ActiveSessionsSection } from "@/components/settings/security/ActiveSessionsSection";
import { MfaSection } from "@/components/settings/security/MfaSection";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { Button } from "@/components/ui/Button";
import { getSecurityCapabilities } from "@/lib/api/security";
import { publicEnv } from "@/lib/public-env";
import { useAuthSession } from "@/lib/use-auth-session";

// Near the end of the page, so it loads apart from it (bundle budget).
const PostureSection = dynamic(
  () =>
    import("@/components/admin/security/PostureSection").then(
      (m) => m.PostureSection,
    ),
  { ssr: false, loading: () => <SkeletonBlock rows={5} /> },
);

/** Rules for everyone first, then the own account, then what is fixed. */
export function SecuritySettingsTab() {
  const t = useTranslations("adminSecurityPolicy");
  const session = useAuthSession().state.session;
  const isAdmin = session?.role === "owner" || session?.role === "admin";
  const capabilities = useMemo(() => getSecurityCapabilities(), []);
  const passwordHref =
    publicEnv(
      "NEXT_PUBLIC_SECURITY_CHANGE_PASSWORD_URL",
      process.env.NEXT_PUBLIC_SECURITY_CHANGE_PASSWORD_URL,
    )?.trim() || "/user/profile";

  return (
    <div className="space-y-12">
      {isAdmin ? (
        <SignInRules
          enabled={capabilities.loginPolicyEnabled}
          ownEmail={session.email}
        />
      ) : null}
      <MfaSection />
      <ActiveSessionsSection capabilities={capabilities} />
      <Section
        title={t("password.title")}
        description={t("password.description")}
      >
        <Button href={passwordHref}>{t("password.change")}</Button>
      </Section>
      <PostureSection enabled={capabilities.postureEnabled} />
      {session ? <SignInDetails session={session} /> : null}
    </div>
  );
}
