"use client";

import { useForm } from "react-hook-form";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { FormFooter } from "@/components/admin/kit/FormFooter";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import {
  getFreshnessThresholds,
  patchFreshnessThresholds,
  type FreshnessThresholdsResponse,
} from "@/lib/api/freshness-thresholds";

const QUERY_KEY = ["admin", "freshness-thresholds"] as const;
const MAX_DAYS = 3650;

const toDraft = (rules: FreshnessThresholdsResponse) => ({
  stale: rules.warn_stale_after_days?.toString() ?? "",
  unreviewed: rules.warn_unreviewed_after_days?.toString() ?? "",
  excludeDeprecated: rules.auto_exclude_deprecated,
  excludeExpired: rules.auto_exclude_expired,
});
const isDays = (value: string) =>
  value === "" ||
  (/^\d+$/.test(value) && Number(value) >= 1 && Number(value) <= MAX_DAYS);
const toDays = (value: string) => (value === "" ? null : Number(value));

function RulesForm({ rules }: { rules: FreshnessThresholdsResponse }) {
  const t = useTranslations("adminFreshness");
  const queryClient = useQueryClient();
  const form = useForm({ defaultValues: toDraft(rules), mode: "onChange" });
  const { errors, isDirty, isValid } = form.formState;
  const mutation = useMutation({
    mutationFn: patchFreshnessThresholds,
    onSuccess: (saved) => {
      queryClient.setQueryData(QUERY_KEY, saved);
      form.reset(toDraft(saved));
    },
  });
  const daysError = (field: "stale" | "unreviewed") =>
    errors[field] ? t("daysInvalid", { max: MAX_DAYS }) : null;
  return (
    <form
      data-testid="freshness-threshold-form"
      onSubmit={form.handleSubmit((draft) =>
        mutation.mutate({
          warn_stale_after_days: toDays(draft.stale),
          warn_unreviewed_after_days: toDays(draft.unreviewed),
          auto_exclude_deprecated: draft.excludeDeprecated,
          auto_exclude_expired: draft.excludeExpired,
        }),
      )}
      className="space-y-6"
    >
      <Field
        label={t("stale")}
        hint={t("staleHint")}
        error={daysError("stale")}
      >
        <Input
          {...form.register("stale", { validate: isDays })}
          inputMode="numeric"
          placeholder={t("systemDefault")}
        />
      </Field>
      <Field
        label={t("unreviewed")}
        hint={t("unreviewedHint")}
        error={daysError("unreviewed")}
      >
        <Input
          {...form.register("unreviewed", { validate: isDays })}
          inputMode="numeric"
          placeholder={t("systemDefault")}
        />
      </Field>
      <Checkbox
        {...form.register("excludeDeprecated")}
        label={t("excludeDeprecated")}
        description={t("excludeDeprecatedHint")}
      />
      <Checkbox
        {...form.register("excludeExpired")}
        label={t("excludeExpired")}
        description={t("excludeExpiredHint")}
      />
      <FormFooter
        isDirty={isDirty}
        canSave={isValid}
        pending={mutation.isPending}
        error={mutation.error}
        saved={mutation.isSuccess}
        updatedAt={rules.updated_at}
      />
    </form>
  );
}

/** When answers warn about old sources, and which sources they leave out. */
export function AdminFreshnessThresholdPage() {
  const t = useTranslations("adminFreshness");
  const query = useQuery({
    queryKey: QUERY_KEY,
    queryFn: getFreshnessThresholds,
    staleTime: 30_000,
  });
  return (
    <TabPage narrow description={t("description")}>
      <SectionState
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
      >
        {query.data ? <RulesForm rules={query.data} /> : null}
      </SectionState>
    </TabPage>
  );
}
