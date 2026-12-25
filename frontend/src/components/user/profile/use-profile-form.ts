"use client";

import { useMemo, useSyncExternalStore } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocale } from "next-intl";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";

import { applyDisplayLanguage } from "@/components/user/profile/profile-values";
import type { SupportedLocale } from "@/i18n/routing";
import { getMe, getProfileCapabilities, updateMe } from "@/lib/api/profile";
import { queryKeys } from "@/lib/api/query";
import {
  parseProfileUiPreferences,
  PROFILE_UI_STORAGE_KEY,
  saveProfileUiPreferences,
} from "@/lib/schemas/settings";
import {
  createDefaultSettingsPreferences,
  loadSettingsPreferences,
  persistSettingsPreferences,
  type SettingsPreferences,
} from "@/lib/settings-preferences";

export type PersonalValues = {
  name: string;
  language: SupportedLocale;
  timezone: string;
};

/** "remote": in the account. "local": in this browser only. */
export type SavedWhere = "remote" | "local";

const KEEP_EDITS = { resetOptions: { keepDirtyValues: true } };
// `reset` also applies KEEP_EDITS unless told otherwise.
const DROP_EDITS = { keepDirtyValues: false };
const noSubscription = () => () => {};
const readStored = () => window.localStorage.getItem(PROFILE_UI_STORAGE_KEY);

/** Name, language, time zone, answer defaults and notifications, saved together. */
export function useProfileForm(onSaved: (where: SavedWhere) => void) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const locale = useLocale() as SupportedLocale;
  const canEditName = getProfileCapabilities().meEnabled;

  const me = useQuery({
    queryKey: queryKeys.profileMe,
    queryFn: getMe,
    enabled: canEditName,
    retry: false,
  });
  const preferences = useQuery({
    queryKey: queryKeys.settingsPreferences,
    queryFn: loadSettingsPreferences,
  });

  const stored = useSyncExternalStore(noSubscription, readStored, () => null);
  const uiPreferences = useMemo(
    () => parseProfileUiPreferences(stored),
    [stored],
  );
  const savedName = me.data?.name ?? "";
  const personalValues = useMemo<PersonalValues>(
    () => ({
      name: savedName,
      // The language on screen, also when it was chosen outside this page.
      language: locale,
      timezone: uiPreferences.timezone,
    }),
    [savedName, locale, uiPreferences.timezone],
  );
  const personal = useForm<PersonalValues>({
    defaultValues: personalValues,
    values: personalValues,
    ...KEEP_EDITS,
  });
  const answers = useForm<SettingsPreferences>({
    defaultValues: createDefaultSettingsPreferences(),
    values: preferences.data,
    ...KEEP_EDITS,
  });
  const personalDirty = personal.formState.isDirty;
  const answersDirty = answers.formState.isDirty;

  const save = useMutation({
    mutationFn: async (values: PersonalValues): Promise<SavedWhere> => {
      // Language and time zone live in this browser and must not depend on
      // the profile or preferences endpoint.
      saveProfileUiPreferences({
        ...uiPreferences,
        language: values.language,
        timezone: values.timezone,
      });
      if (values.language !== locale) {
        applyDisplayLanguage(values.language);
        router.refresh();
      }
      const name = values.name.trim();
      let where: SavedWhere = "local";
      const profile = name === savedName ? null : await updateMe({ name });
      personal.reset({ ...values, name }, DROP_EDITS);
      if (profile) {
        queryClient.setQueryData(queryKeys.profileMe, profile);
        where = "remote";
      }
      if (answersDirty) {
        const result = await persistSettingsPreferences(answers.getValues());
        queryClient.setQueryData(
          queryKeys.settingsPreferences,
          result.preferences,
        );
        answers.reset(result.preferences, DROP_EDITS);
        where = result.persistenceScope;
      }
      return where;
    },
    onSuccess: onSaved,
  });

  return {
    me,
    preferences,
    personal,
    answers,
    save,
    savedName,
    canEditName,
    isDirty: personalDirty || answersDirty,
    submit: personal.handleSubmit((values) => save.mutate(values)),
    discard: () => {
      save.reset();
      personal.reset(personalValues, DROP_EDITS);
      answers.reset(preferences.data, DROP_EDITS);
    },
  };
}

export type ProfileForm = ReturnType<typeof useProfileForm>;
