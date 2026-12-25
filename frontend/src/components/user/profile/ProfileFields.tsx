"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { useRoleLabel } from "@/components/admin/insights/use-role-label";
import { ContextualHelpLink } from "@/components/help/ContextualHelpLink";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { FormSection } from "@/components/ui/FormSection";
import { Input, Select } from "@/components/ui/Input";
import { PhotoField } from "@/components/user/profile/PhotoField";
import {
  deriveDisplayName,
  timeZoneLabel,
} from "@/components/user/profile/profile-values";
import type { ProfileForm } from "@/components/user/profile/use-profile-form";
import { getApiErrorMessage } from "@/lib/api/errors";
import { LANGUAGE_OPTIONS, TIMEZONE_OPTIONS } from "@/lib/schemas/settings";
import { useAuthSession } from "@/lib/use-auth-session";

function UserId({ value }: { value: string }) {
  const t = useTranslations("settings.profile");
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <span dir="ltr" className="font-mono text-[13px] break-all">
        {value}
      </span>
      <Button
        size="sm"
        variant="ghost"
        onClick={() =>
          void navigator.clipboard.writeText(value).then(() => setCopied(true))
        }
      >
        {copied ? t("copied") : t("copyId")}
      </Button>
    </span>
  );
}

/** Photo, name and the parts of the account a person cannot change. */
export function AboutYouSection({
  form,
  onDone,
}: {
  form: ProfileForm;
  onDone: (message: string) => void;
}) {
  const t = useTranslations("settings.profile");
  const roleLabel = useRoleLabel();
  const session = useAuthSession().state.session;
  const email = session?.email ?? "";
  const name = form.savedName || deriveDisplayName(email);
  const facts = [
    form.canEditName ? null : { label: t("fullName"), value: name || "-" },
    { label: t("emailAddress"), value: email || "-" },
    { label: t("role"), value: roleLabel(session?.role ?? "member") },
    session?.userId
      ? { label: t("userId"), value: <UserId value={session.userId} /> }
      : null,
  ].filter((fact) => fact !== null);
  return (
    <FormSection title={t("aboutYou")}>
      <PhotoField
        name={name}
        photoUrl={form.me.data?.avatarUrl ?? null}
        onDone={onDone}
      />
      {form.me.isError ? (
        <ErrorState
          compact
          error={form.me.error}
          description={getApiErrorMessage(form.me.error)}
          onRetry={() => void form.me.refetch()}
        />
      ) : form.me.data ? (
        <Field
          label={t("fullName")}
          error={form.personal.formState.errors.name?.message}
        >
          <Input
            autoComplete="name"
            maxLength={200}
            {...form.personal.register("name", {
              validate: (value) => value.trim() !== "" || t("nameRequired"),
            })}
          />
        </Field>
      ) : form.canEditName ? (
        <LoadingState compact title={t("fullName")} />
      ) : null}
      <dl className="grid gap-4 sm:grid-cols-2">
        {facts.map((fact) => (
          <div key={fact.label} className="min-w-0 last:sm:col-span-2">
            <dt className="text-app-ink-muted text-sm">{fact.label}</dt>
            <dd className="text-app-ink mt-0.5 text-sm break-words">
              {fact.value}
            </dd>
          </div>
        ))}
      </dl>
    </FormSection>
  );
}

export function LanguageSection({ form }: { form: ProfileForm }) {
  const t = useTranslations("settings.profile");
  return (
    <FormSection
      title={t("languageAndTime")}
      description={
        <>
          {t("languageAndTimeHint")} <ContextualHelpLink topic="multilingual" />
        </>
      }
    >
      <Field label={t("displayLanguage")}>
        <Select {...form.personal.register("language")}>
          {LANGUAGE_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </Select>
      </Field>
      <Field label={t("timezone")}>
        <Select {...form.personal.register("timezone")}>
          {TIMEZONE_OPTIONS.map(({ value }) => (
            <option key={value} value={value}>
              {value ? timeZoneLabel(value) : t("timezoneOfBrowser")}
            </option>
          ))}
        </Select>
      </Field>
    </FormSection>
  );
}
