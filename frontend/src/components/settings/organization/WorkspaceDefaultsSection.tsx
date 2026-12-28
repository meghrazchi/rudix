"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm } from "react-hook-form";

import { EditForm } from "@/components/admin/insights/EditForm";
import {
  settingsToForm,
  toList,
  toNullableNumber,
  type WorkspaceDefaultsFormValues,
} from "@/components/settings/organization/orgSettingsShared";
import {
  notKept,
  SaveResult,
} from "@/components/settings/organization/SaveResult";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { FormSection } from "@/components/ui/FormSection";
import { Input, Select } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import {
  getOrganizationSettings,
  isOrganizationEndpointUnavailableError,
  updateOrganizationSettings,
  type getOrganizationCapabilities,
  type OrganizationSettings,
} from "@/lib/api/organization";
import { queryKeys } from "@/lib/api/query";

const RETENTION_DAYS = [30, 60, 90, 180, 365];
const FEATURES = [
  "evaluationAccess",
  "agenticAccess",
  "mcpAccess",
  "analyticsEnabled",
] as const;

function DefaultsForm({ settings }: { settings: OrganizationSettings }) {
  const t = useTranslations("settings.organization.workspace");
  const queryClient = useQueryClient();
  const form = useForm<WorkspaceDefaultsFormValues>({
    defaultValues: settingsToForm(settings),
  });
  const save = useMutation({
    mutationFn: async (values: WorkspaceDefaultsFormValues) => {
      const payload = {
        default_member_role: values.defaultMemberRole,
        invite_only: values.inviteOnly,
        allowed_email_domains: toList(values.allowedEmailDomains),
        default_document_visibility: values.defaultDocumentVisibility,
        default_collection: values.defaultCollection.trim() || null,
        retention_days: toNullableNumber(values.retentionDays),
        source_download: values.sourceDownload,
        evaluation_access: values.evaluationAccess,
        agentic_access: values.agenticAccess,
        mcp_access: values.mcpAccess,
        analytics_enabled: values.analyticsEnabled,
      };
      const updated = await updateOrganizationSettings(payload);
      return {
        updated,
        lost: notKept(payload, updated, {
          default_member_role: t("defaultMemberRole"),
          invite_only: t("inviteOnly"),
          allowed_email_domains: t("allowedEmailDomains"),
          default_document_visibility: t("defaultDocumentVisibility"),
          default_collection: t("defaultCollection"),
          retention_days: t("retentionPolicy"),
          source_download: t("sourceDownload"),
          evaluation_access: t("evaluationAccess"),
          agentic_access: t("agenticAccess"),
          mcp_access: t("mcpAccess"),
          analytics_enabled: t("analyticsEnabled"),
        }),
      };
    },
    onSuccess: ({ updated }) => {
      queryClient.setQueryData(queryKeys.organization.settings, updated);
      form.reset(settingsToForm(updated));
    },
  });
  // A number of days set through the API stays visible and selectable.
  const days = [...new Set([...RETENTION_DAYS, settings.retention_days ?? 30])];
  return (
    <EditForm
      onSubmit={form.handleSubmit((values) => save.mutate(values))}
      isDirty={form.formState.isDirty}
      save={save}
      onDiscard={() => {
        save.reset();
        form.reset();
      }}
      result={save.data ? <SaveResult lost={save.data.lost} /> : null}
    >
      <FormSection title={t("peopleTitle")} description={t("peopleHint")}>
        <Field label={t("defaultMemberRole")}>
          <Select {...form.register("defaultMemberRole")}>
            <option value="member">{t("roleMember")}</option>
            <option value="viewer">{t("roleViewer")}</option>
          </Select>
        </Field>
        <Checkbox
          label={t("inviteOnly")}
          description={t("inviteOnlyDesc")}
          {...form.register("inviteOnly")}
        />
        <Field
          label={t("allowedEmailDomains")}
          hint={t("allowedEmailDomainsHint")}
        >
          <Input
            dir="ltr"
            placeholder="example.com, partner.org"
            {...form.register("allowedEmailDomains")}
          />
        </Field>
      </FormSection>
      <FormSection title={t("documentsTitle")}>
        <Field label={t("defaultDocumentVisibility")}>
          <Select {...form.register("defaultDocumentVisibility")}>
            <option value="private">{t("visibilityPrivate")}</option>
            <option value="public">{t("visibilityPublic")}</option>
          </Select>
        </Field>
        <Field label={t("sourceDownload")}>
          <Select {...form.register("sourceDownload")}>
            <option value="all">{t("sourceAll")}</option>
            <option value="admins">{t("sourceAdmins")}</option>
            <option value="none">{t("sourceNone")}</option>
          </Select>
        </Field>
        <Field label={t("retentionPolicy")}>
          <Select {...form.register("retentionDays")}>
            <option value="">{t("noRetentionLimit")}</option>
            {days.map((count) => (
              <option key={count} value={count}>
                {t("days", { count })}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("defaultCollection")} hint={t("defaultCollectionHint")}>
          <Input {...form.register("defaultCollection")} />
        </Field>
      </FormSection>
      <FormSection title={t("featuresTitle")}>
        {FEATURES.map((feature) => (
          <Checkbox
            key={feature}
            label={t(feature)}
            description={t(`${feature}Desc`)}
            {...form.register(feature)}
          />
        ))}
      </FormSection>
    </EditForm>
  );
}

/** What new people and new documents start with. */
export function WorkspaceDefaultsSection({
  capabilities,
  isAdmin,
}: {
  capabilities: ReturnType<typeof getOrganizationCapabilities>;
  isAdmin: boolean;
}) {
  const t = useTranslations("settings.organization.workspace");
  const query = useQuery({
    queryKey: queryKeys.organization.settings,
    queryFn: getOrganizationSettings,
    enabled: capabilities.settingsEnabled && isAdmin,
    retry: false,
  });
  if (
    !capabilities.settingsEnabled ||
    isOrganizationEndpointUnavailableError(query.error)
  ) {
    return <p className="text-app-ink-muted text-sm">{t("unavailable")}</p>;
  }
  if (!isAdmin) {
    return (
      <ForbiddenState
        compact
        title={t("restrictedTitle")}
        description={t("restrictedDesc")}
      />
    );
  }
  return (
    <SectionState
      isLoading={query.isPending}
      error={query.error}
      onRetry={() => void query.refetch()}
    >
      {query.data ? <DefaultsForm settings={query.data} /> : null}
    </SectionState>
  );
}
