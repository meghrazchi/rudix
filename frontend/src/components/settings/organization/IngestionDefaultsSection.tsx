"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { FormFooter } from "@/components/admin/kit/FormFooter";
import {
  ingestionDefaultsSchema,
  ingestionToForm,
  toList,
  toNullableNumber,
  type IngestionDefaultsFormValues,
} from "@/components/settings/organization/orgSettingsShared";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import {
  getIngestionDefaults,
  isOrganizationEndpointUnavailableError,
  updateIngestionDefaults,
  type getOrganizationCapabilities,
  type IngestionDefaults,
} from "@/lib/api/organization";
import { queryKeys } from "@/lib/api/query";

const isCount = (value: string) =>
  value.trim() === "" || /^[1-9]\d*$/.test(value.trim());

function RulesForm({ rules }: { rules: IngestionDefaults }) {
  const t = useTranslations("adminProcessing.rules");
  const queryClient = useQueryClient();
  const form = useForm<IngestionDefaultsFormValues>({
    resolver: zodResolver(
      ingestionDefaultsSchema
        .refine((values) => isCount(values.maxUploadSizeMb), {
          path: ["maxUploadSizeMb"],
        })
        .refine((values) => isCount(values.maxPageCount), {
          path: ["maxPageCount"],
        }),
    ),
    defaultValues: ingestionToForm(rules),
    mode: "onChange",
  });
  const { errors, isDirty } = form.formState;
  const mutation = useMutation({
    mutationFn: (values: IngestionDefaultsFormValues) =>
      updateIngestionDefaults({
        allowed_file_types: toList(values.allowedFileTypes),
        max_upload_size_mb: toNullableNumber(values.maxUploadSizeMb),
        max_page_count: toNullableNumber(values.maxPageCount),
        duplicate_handling: values.duplicateHandling,
        auto_index: values.autoIndex,
        reindex_policy: values.reindexPolicy,
        retry_policy: values.retryPolicy,
        default_metadata_tags: toList(values.defaultMetadataTags),
      }),
    onSuccess: (saved) => {
      queryClient.setQueryData(queryKeys.organization.ingestion, saved);
      form.reset(ingestionToForm(saved));
    },
  });
  const countError = (field: "maxUploadSizeMb" | "maxPageCount") =>
    errors[field] ? t("countInvalid") : null;
  return (
    <form
      onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
      className="space-y-6"
    >
      <Field label={t("fileTypes")} hint={t("fileTypesHint")}>
        <Input
          {...form.register("allowedFileTypes")}
          dir="ltr"
          placeholder="pdf, docx, txt"
        />
      </Field>
      <Field
        label={t("maxSize")}
        hint={t("noOwnLimit")}
        error={countError("maxUploadSizeMb")}
      >
        <Input {...form.register("maxUploadSizeMb")} inputMode="numeric" />
      </Field>
      <Field
        label={t("maxPages")}
        hint={t("noOwnLimit")}
        error={countError("maxPageCount")}
      >
        <Input {...form.register("maxPageCount")} inputMode="numeric" />
      </Field>
      <Field label={t("duplicates")}>
        <Select {...form.register("duplicateHandling")}>
          {(["skip", "replace", "allow"] as const).map((value) => (
            <option key={value} value={value}>
              {t(`duplicateChoices.${value}`)}
            </option>
          ))}
        </Select>
      </Field>
      <Checkbox
        {...form.register("autoIndex")}
        label={t("autoIndex")}
        description={t("autoIndexHint")}
      />
      <Field label={t("reindex")}>
        <Select {...form.register("reindexPolicy")}>
          <option value="on_update">{t("reindexOnUpdate")}</option>
          <option value="manual">{t("reindexManual")}</option>
        </Select>
      </Field>
      <Field label={t("retry")}>
        <Select {...form.register("retryPolicy")}>
          <option value="never">{t("retryNever")}</option>
          <option value="once">{t("retryOnce")}</option>
          <option value="three_times">{t("retryThree")}</option>
        </Select>
      </Field>
      <Field label={t("tags")} hint={t("tagsHint")}>
        <Input {...form.register("defaultMetadataTags")} />
      </Field>
      <FormFooter
        isDirty={isDirty}
        pending={mutation.isPending}
        error={mutation.error}
        saved={mutation.isSuccess}
        onDiscard={() => {
          mutation.reset();
          form.reset();
        }}
      />
    </form>
  );
}

/** What happens with a file after the upload. */
export function IngestionDefaultsSection({
  capabilities,
  isAdmin,
}: {
  capabilities: ReturnType<typeof getOrganizationCapabilities>;
  isAdmin: boolean;
}) {
  const t = useTranslations("adminProcessing.rules");
  const enabled = capabilities.ingestionEnabled;
  const query = useQuery({
    queryKey: queryKeys.organization.ingestion,
    queryFn: getIngestionDefaults,
    enabled: enabled && isAdmin,
    retry: false,
  });
  if (!isAdmin) {
    return (
      <ForbiddenState title={t("restricted")} description={t("adminsOnly")} />
    );
  }
  return (
    <TabPage narrow description={t("description")}>
      {!enabled || isOrganizationEndpointUnavailableError(query.error) ? (
        <p className="text-app-ink-muted text-sm">{t("unavailable")}</p>
      ) : (
        <SectionState
          isLoading={query.isLoading}
          error={query.error}
          onRetry={() => void query.refetch()}
        >
          {query.data ? <RulesForm rules={query.data} /> : null}
        </SectionState>
      )}
    </TabPage>
  );
}
