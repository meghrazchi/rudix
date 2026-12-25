"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { SectionState } from "@/components/ui/SectionState";
import { queryKeys } from "@/lib/api/query";
import { getSecurityPosture, type SecurityPosture } from "@/lib/api/security";

const CHECKS = [
  "prompt_injection_protection",
  "citation_validation",
  "tenant_isolation",
  "output_validation",
  "tool_policy_enforced",
] as const satisfies readonly (keyof SecurityPosture)[];

/** Protections of the answers; read only, the deployment sets them. */
export function PostureSection({ enabled }: { enabled: boolean }) {
  const t = useTranslations("adminSecurityPolicy");
  const postureQuery = useQuery({
    queryKey: queryKeys.security.posture,
    queryFn: getSecurityPosture,
    enabled,
    retry: false,
  });
  const posture = postureQuery.data;
  return (
    <Section title={t("posture.title")} description={t("posture.description")}>
      {enabled ? (
        <SectionState
          isLoading={postureQuery.isLoading}
          error={postureQuery.error}
          onRetry={() => void postureQuery.refetch()}
        >
          <ul className="border-app-border border-t text-sm">
            {CHECKS.map((check) => {
              const state = posture?.[check] ?? null;
              return (
                <li
                  key={check}
                  className="border-app-border flex items-start justify-between gap-6 border-b py-3"
                >
                  <div>
                    <p className="text-app-ink">{t(`posture.${check}`)}</p>
                    <p className="text-app-ink-subtle mt-0.5">
                      {t(`posture.${check}_hint`)}
                    </p>
                  </div>
                  <span className="shrink-0">
                    <StateText
                      tone={state === false ? "danger" : "neutral"}
                      label={t(
                        state === null
                          ? "posture.unknown"
                          : state
                            ? "posture.on"
                            : "posture.off",
                      )}
                    />
                  </span>
                </li>
              );
            })}
          </ul>
          {posture?.last_audit_at ? (
            <p className="text-app-ink-subtle mt-3 text-sm">
              {t("posture.checked")} <When value={posture.last_audit_at} />
            </p>
          ) : null}
        </SectionState>
      ) : (
        <p className="text-app-ink-muted text-sm">{t("posture.noData")}</p>
      )}
    </Section>
  );
}
