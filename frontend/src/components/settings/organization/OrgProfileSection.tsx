"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocale, useTranslations } from "next-intl";
import { useForm } from "react-hook-form";

import { CopyableId } from "@/components/admin/insights/CopyableId";
import { Details } from "@/components/admin/insights/Details";
import {
  domainPattern,
  profileToForm,
  slugPattern,
  toList,
  type OrgProfileFormValues,
} from "@/components/settings/organization/orgSettingsShared";
import {
  notKept,
  SaveResult,
} from "@/components/settings/organization/SaveResult";
import { FormTemplate } from "@/components/templates/FormTemplate";
import { PageContainer } from "@/components/templates/PageContainer";
import { Field } from "@/components/ui/Field";
import { FormSection } from "@/components/ui/FormSection";
import { Input, Textarea } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { SectionState } from "@/components/ui/SectionState";
import type { SupportedLocale } from "@/i18n/routing";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  getOrganizationProfile,
  isOrganizationEndpointUnavailableError,
  updateOrganizationProfile,
  type getOrganizationCapabilities,
  type OrganizationProfile,
} from "@/lib/api/organization";
import { queryKeys } from "@/lib/api/query";
import { formatDate } from "@/lib/i18n-format";
import { orgAvatarColor, orgInitials } from "@/lib/workspace";

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

type OrgProfileSectionProps = {
  capabilities: ReturnType<typeof getOrganizationCapabilities>;
  isAdmin: boolean;
  session: {
    organizationId?: string | null;
    organizationName?: string | null;
  } | null;
  billingHref: string;
};

/** Page heading from the navigation, so both names always agree. */
function useHeading() {
  const t = useTranslations("nav.items.organizationProfile");
  return { title: t("label"), description: t("description") };
}

function useAccountFacts(
  { session, billingHref }: OrgProfileSectionProps,
  profile: OrganizationProfile | undefined,
) {
  const t = useTranslations("settings.organization.profile");
  const locale = useLocale() as SupportedLocale;
  const id = session?.organizationId;
  return [
    { label: t("orgId"), value: id ? <CopyableId value={id} /> : null },
    {
      label: t("currentPlan"),
      value: profile ? (
        <>
          {profile.plan ?? "-"}{" "}
          <Link
            href={billingHref}
            className="app-focus text-app-accent rounded hover:underline"
          >
            {t("viewBilling")}
          </Link>
        </>
      ) : null,
    },
    {
      label: t("created"),
      value: profile?.created_at
        ? formatDate(profile.created_at, locale)
        : null,
    },
  ];
}

function ProfileForm({
  profile,
  ...props
}: OrgProfileSectionProps & { profile: OrganizationProfile }) {
  const t = useTranslations("settings.organization.profile");
  const queryClient = useQueryClient();
  const facts = useAccountFacts(props, profile);
  const form = useForm<OrgProfileFormValues>({
    defaultValues: profileToForm(profile),
  });
  const { errors, isDirty } = form.formState;
  const save = useMutation({
    mutationFn: async (values: OrgProfileFormValues) => {
      const payload = {
        name: values.name.trim(),
        slug: values.slug.trim(),
        primary_domain: values.primaryDomain.trim() || null,
        domain_allowlist: toList(values.domainAllowlist),
        support_email: values.supportEmail.trim() || null,
        description: values.description.trim() || null,
      };
      const updated = await updateOrganizationProfile(payload);
      return {
        updated,
        lost: notKept(payload, updated, {
          name: t("name"),
          slug: t("slug"),
          primary_domain: t("primaryDomain"),
          domain_allowlist: t("domainAllowlist"),
          support_email: t("supportEmail"),
          description: t("description"),
        }),
      };
    },
    onSuccess: ({ updated }) => {
      queryClient.setQueryData(queryKeys.organization.profile, updated);
      form.reset(profileToForm(updated));
    },
  });
  const name = form.watch("name").trim();
  const colors = orgAvatarColor(name);
  return (
    <FormTemplate
      {...useHeading()}
      onSubmit={form.handleSubmit((values) => save.mutate(values))}
      isDirty={isDirty}
      isSaving={save.isPending}
      onDiscard={() => {
        save.reset();
        form.reset();
      }}
      error={save.error ? getApiErrorMessage(save.error) : null}
      history={
        save.data && !isDirty ? <SaveResult lost={save.data.lost} /> : null
      }
    >
      <FormSection title={t("nameTitle")} description={t("avatarHint")}>
        <div className="flex items-end gap-4">
          <span
            aria-hidden="true"
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-sm font-semibold"
            style={{ backgroundColor: colors.bg, color: colors.text }}
          >
            {name ? orgInitials(name) : "?"}
          </span>
          <div className="min-w-0 flex-1">
            <Field label={t("name")} error={errors.name?.message}>
              <Input
                {...form.register("name", {
                  validate: (value) =>
                    value.trim() !== "" || t("errors.nameRequired"),
                })}
              />
            </Field>
          </div>
        </div>
        <Field
          label={t("slug")}
          hint={t("slugHint")}
          error={errors.slug?.message}
        >
          <Input
            dir="ltr"
            {...form.register("slug", {
              validate: (value) =>
                slugPattern.test(value.trim()) || t("errors.slug"),
            })}
          />
        </Field>
        <Field label={t("description")}>
          <Textarea rows={3} {...form.register("description")} />
        </Field>
      </FormSection>
      <FormSection title={t("domainsTitle")}>
        <Field label={t("primaryDomain")} error={errors.primaryDomain?.message}>
          <Input
            dir="ltr"
            placeholder="example.com"
            {...form.register("primaryDomain", {
              validate: (value) =>
                value.trim() === "" ||
                domainPattern.test(value.trim()) ||
                t("errors.domain"),
            })}
          />
        </Field>
        <Field label={t("domainAllowlist")} hint={t("domainAllowlistHint")}>
          <Input
            dir="ltr"
            placeholder="example.com, partner.org"
            {...form.register("domainAllowlist")}
          />
        </Field>
      </FormSection>
      <FormSection title={t("supportTitle")}>
        <Field label={t("supportEmail")} error={errors.supportEmail?.message}>
          <Input
            type="email"
            dir="ltr"
            placeholder="support@example.com"
            {...form.register("supportEmail", {
              validate: (value) =>
                value.trim() === "" ||
                EMAIL.test(value.trim()) ||
                t("errors.email"),
            })}
          />
        </Field>
      </FormSection>
      <FormSection title={t("accountTitle")}>
        <Details items={facts} />
      </FormSection>
    </FormTemplate>
  );
}

/** Name, addresses and plan of the organization; admins may change them. */
export function OrgProfileSection(props: OrgProfileSectionProps) {
  const t = useTranslations("settings.organization.profile");
  const heading = useHeading();
  const { capabilities, isAdmin, session } = props;
  const query = useQuery({
    queryKey: queryKeys.organization.profile,
    queryFn: getOrganizationProfile,
    enabled: capabilities.profileEnabled,
    retry: false,
  });
  const profile = query.data;
  const facts = useAccountFacts(props, profile);
  if (profile && isAdmin) return <ProfileForm {...props} profile={profile} />;

  const unavailable =
    !capabilities.profileEnabled ||
    isOrganizationEndpointUnavailableError(query.error);
  return (
    <PageContainer width="narrow">
      <PageHeader {...heading} />
      <SectionState
        isLoading={!unavailable && query.isPending}
        error={unavailable ? null : query.error}
        onRetry={() => void query.refetch()}
      >
        <Details
          items={[
            {
              label: t("name"),
              value: profile?.name ?? session?.organizationName,
            },
            ...(profile
              ? [
                  { label: t("slug"), value: profile.slug },
                  { label: t("primaryDomain"), value: profile.primary_domain },
                  { label: t("supportEmail"), value: profile.support_email },
                  { label: t("description"), value: profile.description },
                  ...facts,
                ]
              : [facts[0]]),
          ]}
        />
        {unavailable ? (
          <p className="text-app-ink-muted text-sm">{t("unavailable")}</p>
        ) : null}
      </SectionState>
    </PageContainer>
  );
}
