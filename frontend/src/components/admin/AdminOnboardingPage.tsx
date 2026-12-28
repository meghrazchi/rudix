"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { Section } from "@/components/admin/insights/Section";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SectionState } from "@/components/ui/SectionState";
import { Switch } from "@/components/ui/Switch";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  getOnboardingConfig,
  patchOnboardingConfig,
  resetOnboarding,
  type OnboardingConfig,
} from "@/lib/api/onboarding";
import { ONBOARDING_QUERY_KEY } from "@/lib/onboarding";

/** Sample documents and the "Getting started" list for new people. */
export function AdminOnboardingPage() {
  const t = useTranslations("adminOnboarding");
  const queryClient = useQueryClient();
  const [asking, setAsking] = useState(false);
  const query = useQuery({
    queryKey: ONBOARDING_QUERY_KEY,
    queryFn: getOnboardingConfig,
  });
  const store = (config: OnboardingConfig) =>
    queryClient.setQueryData(ONBOARDING_QUERY_KEY, config);
  const samples = useMutation({
    mutationFn: (enabled: boolean) =>
      patchOnboardingConfig({ sample_docs_enabled: enabled }),
    onSuccess: store,
  });
  const reset = useMutation({
    mutationFn: resetOnboarding,
    onSuccess: (config) => {
      store(config);
      setAsking(false);
    },
  });
  const config = query.data;
  return (
    <div className="px-4 py-6 lg:px-8">
      <SectionState
        isLoading={query.isPending}
        error={query.error}
        onRetry={() => void query.refetch()}
      >
        {config ? (
          <div className="max-w-2xl space-y-8">
            <div>
              <Switch
                label={t("samples.label")}
                description={t("samples.description")}
                checked={config.sample_docs_enabled}
                disabled={samples.isPending}
                onCheckedChange={(enabled) => samples.mutate(enabled)}
              />
              {samples.error ? (
                <p role="alert" className="text-app-danger mt-2 text-sm">
                  {getApiErrorMessage(samples.error)}
                </p>
              ) : null}
            </div>
            <Section
              title={t("reset.title")}
              description={t("reset.description")}
            >
              <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                <Button onClick={() => setAsking(true)}>
                  {t("reset.action")}
                </Button>
                <p role="status" className="text-app-ink-muted text-sm">
                  {config.reset_at ? (
                    <>
                      {t("reset.last")} <RelativeDate value={config.reset_at} />
                    </>
                  ) : (
                    t("reset.never")
                  )}
                </p>
              </div>
            </Section>
          </div>
        ) : null}
      </SectionState>
      <ConfirmDialog
        open={asking}
        title={t("reset.confirmTitle")}
        description={t("reset.confirmBody")}
        confirmLabel={t("reset.action")}
        destructive={false}
        pending={reset.isPending}
        error={reset.error ? getApiErrorMessage(reset.error) : null}
        onConfirm={() => reset.mutate()}
        onClose={() => {
          setAsking(false);
          reset.reset();
        }}
      />
    </div>
  );
}
