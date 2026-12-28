"use client";

import { useCallback, useState } from "react";
import { useTranslations } from "next-intl";
import dynamic from "next/dynamic";

import { FormTemplate } from "@/components/templates/FormTemplate";
import { PageContainer } from "@/components/templates/PageContainer";
import { AccountSection } from "@/components/user/profile/AccountSection";
import { AnswerSections } from "@/components/user/profile/AnswerFields";
import {
  AboutYouSection,
  LanguageSection,
} from "@/components/user/profile/ProfileFields";
import { SavedNotice } from "@/components/user/profile/SavedNotice";
import { useProfileForm } from "@/components/user/profile/use-profile-form";
import { getApiErrorMessage } from "@/lib/api/errors";

// Loads on its own (bundle budget); most of it is below the first screen.
const LinkedAccountsSection = dynamic(
  () =>
    import("@/components/user/profile/LinkedAccountsSection").then(
      (m) => m.LinkedAccountsSection,
    ),
  { ssr: false },
);

export function UserProfilePage() {
  const t = useTranslations("settings.profile");
  const tNav = useTranslations("nav.items.profile");
  const [notice, setNotice] = useState<string | null>(null);
  const hideNotice = useCallback(() => setNotice(null), []);
  const form = useProfileForm((where) =>
    setNotice(t(where === "remote" ? "savedSuccessfully" : "savedLocally")),
  );
  return (
    <>
      <FormTemplate
        title={tNav("label")}
        description={tNav("description")}
        onSubmit={form.submit}
        isDirty={form.isDirty}
        isSaving={form.save.isPending}
        onDiscard={form.discard}
        error={form.save.error ? getApiErrorMessage(form.save.error) : null}
      >
        <AboutYouSection form={form} onDone={setNotice} />
        <LanguageSection form={form} />
        <AnswerSections form={form} />
      </FormTemplate>
      <PageContainer width="narrow">
        <LinkedAccountsSection onDone={setNotice} />
        <AccountSection onDone={setNotice} />
      </PageContainer>
      <SavedNotice message={notice} onGone={hideNotice} />
    </>
  );
}
