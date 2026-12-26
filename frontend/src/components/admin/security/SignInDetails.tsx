"use client";

import { useMemo } from "react";
import { useTranslations } from "next-intl";

import { Disclosure, Facts } from "@/components/admin/kit/Section";
import { When } from "@/components/admin/kit/When";
import { roleKey } from "@/components/admin/team/teamShared";
import { getJwtExpirationTimeMs } from "@/lib/api/request";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { getFrontendRuntimeConfig } from "@/lib/runtime-config";

/** Facts support asks for; never the token itself. */
export function SignInDetails({ session }: { session: AuthenticatedSession }) {
  const t = useTranslations("adminSecurityPolicy");
  const tTeam = useTranslations("adminTeam");
  const provider = useMemo(
    () => getFrontendRuntimeConfig().authProviderRaw?.trim() || "-",
    [],
  );
  const expires = getJwtExpirationTimeMs(session.accessToken ?? null);
  return (
    <div className="border-app-border border-b">
      <Disclosure label={t("details.title")}>
        <Facts
          items={[
            { label: t("details.email"), value: session.email ?? "-" },
            {
              label: t("details.role"),
              value: tTeam(roleKey(session.role)),
            },
            { label: t("details.provider"), value: provider },
            {
              label: t("details.expires"),
              value: (
                <When
                  value={expires ? new Date(expires).toISOString() : null}
                />
              ),
            },
            {
              label: t("details.organization"),
              value: (
                <span className="break-all">
                  {session.organizationId ?? "-"}
                </span>
              ),
            },
          ]}
        />
      </Disclosure>
    </div>
  );
}
