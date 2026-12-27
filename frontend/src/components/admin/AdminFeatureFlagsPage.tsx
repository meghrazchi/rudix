"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  FEATURE_FILTERS,
  groupFeatures,
  passes,
  type FeatureFilter,
} from "@/components/admin/features/feature-groups";
import { FeatureDialog } from "@/components/admin/features/FeatureDialog";
import { FeatureRow } from "@/components/admin/features/FeatureRow";
import { Section } from "@/components/admin/insights/Section";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { PageContainer } from "@/components/templates/PageContainer";
import { Input, Select } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { SectionState } from "@/components/ui/SectionState";
import { useUrlState } from "@/components/ui/use-url-state";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  clearAdminFeatureFlag,
  listAdminFeatureFlags,
  setAdminFeatureFlag,
  type FeatureFlagDetail,
} from "@/lib/api/feature-flags";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { isForbiddenError } from "@/lib/forbidden";
import { useAuthSession } from "@/lib/use-auth-session";

/** Turn features on or off for the whole organization. */
export function AdminFeatureFlagsPage() {
  const t = useTranslations("adminFeatureFlags");
  const tNav = useTranslations("nav.items.features");
  const { state } = useAuthSession();
  const allowed = canViewAdminUsage(state.session?.role);
  const queryClient = useQueryClient();
  const [search, setSearch] = useUrlState("q", "");
  const [filter, setFilter] = useUrlState<FeatureFilter>("show", "all", [
    "all",
    "on",
    "off",
    "changed",
  ]);
  const [asking, setAsking] = useState<FeatureFlagDetail | null>(null);

  const query = useQuery({
    queryKey: queryKeys.admin.featureFlags,
    queryFn: listAdminFeatureFlags,
    enabled: allowed,
  });
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.admin.featureFlags }),
      queryClient.invalidateQueries({ queryKey: queryKeys.featureFlags }),
    ]);
  const change = useMutation({
    mutationFn: ({
      flag,
      reason,
    }: {
      flag: FeatureFlagDetail;
      reason: string | null;
    }) => setAdminFeatureFlag(flag.name, { enabled: !flag.enabled, reason }),
    onSuccess: async () => {
      await refresh();
      setAsking(null);
    },
  });
  const reset = useMutation({
    mutationFn: clearAdminFeatureFlag,
    onSuccess: refresh,
  });

  if (!allowed || isForbiddenError(query.error)) {
    return (
      <PageContainer>
        <ForbiddenState />
      </PageContainer>
    );
  }

  // A feature that is newer than this page still shows, by its name.
  const labelOf = ({ name }: FeatureFlagDetail) =>
    t.has(`flags.${name}`) ? t(`flags.${name}`) : name;
  const aboutOf = ({ name }: FeatureFlagDetail) =>
    t.has(`about.${name}`) ? t(`about.${name}`) : undefined;
  const words = search.trim().toLowerCase();
  const shown = (query.data?.flags ?? []).filter(
    (flag) =>
      passes(flag, filter) &&
      [labelOf(flag), aboutOf(flag), flag.name.replaceAll("_", " ")]
        .join(" ")
        .toLowerCase()
        .includes(words),
  );

  return (
    <PageContainer width="narrow">
      <PageHeader title={tNav("label")} description={tNav("description")} />
      <div className="flex flex-wrap gap-3">
        <div className="min-w-0 flex-1 basis-56">
          <Input
            type="search"
            aria-label={t("search")}
            placeholder={t("search")}
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </div>
        <div className="w-44">
          <Select
            aria-label={t("show")}
            value={filter}
            onChange={(event) => setFilter(event.target.value as FeatureFilter)}
          >
            {FEATURE_FILTERS.map((option) => (
              <option key={option} value={option}>
                {t(`filters.${option}`)}
              </option>
            ))}
          </Select>
        </div>
      </div>
      {reset.error ? (
        <p role="alert" className="text-app-danger text-sm">
          {getApiErrorMessage(reset.error)}
        </p>
      ) : null}
      <SectionState
        isLoading={query.isPending}
        error={query.error}
        onRetry={() => void query.refetch()}
        isEmpty={shown.length === 0}
        emptyTitle={t("noMatch")}
        emptyDescription={t("noMatchHint")}
      >
        <div className="space-y-8">
          {groupFeatures(shown).map(({ group, flags }) => (
            <Section key={group} title={t(`groups.${group}`)}>
              <ul className="divide-app-border border-app-border divide-y border-y">
                {flags.map((flag) => (
                  <FeatureRow
                    key={flag.name}
                    flag={flag}
                    label={labelOf(flag)}
                    about={aboutOf(flag)}
                    busy={reset.isPending && reset.variables === flag.name}
                    onToggle={() => {
                      change.reset();
                      setAsking(flag);
                    }}
                    onReset={() => reset.mutate(flag.name)}
                  />
                ))}
              </ul>
            </Section>
          ))}
        </div>
      </SectionState>
      {asking ? (
        <FeatureDialog
          flag={asking}
          label={labelOf(asking)}
          about={aboutOf(asking)}
          pending={change.isPending}
          error={change.error ? getApiErrorMessage(change.error) : null}
          onConfirm={(reason) => change.mutate({ flag: asking, reason })}
          onClose={() => setAsking(null)}
        />
      ) : null}
    </PageContainer>
  );
}
