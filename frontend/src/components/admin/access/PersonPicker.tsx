"use client";

import { useTranslations } from "next-intl";

import {
  SearchPicker,
  type PickerOption,
  type PickerSource,
} from "@/components/admin/kit/SearchPicker";
import {
  searchOrgUsers,
  type OrgMemberResult,
} from "@/lib/api/access-debugger";

export const personOption = (person: OrgMemberResult): PickerOption => ({
  id: person.user_id,
  name: person.display_name ?? person.email,
  detail: person.email,
});

const PEOPLE: PickerSource = {
  key: "people",
  load: async (q) =>
    (await searchOrgUsers({ q, limit: 10 })).items.map(personOption),
};

/** Finds one person of the organization by name or email. */
export function PersonPicker({
  value,
  onSelect,
  required,
}: {
  value: PickerOption | null;
  onSelect: (person: PickerOption | null) => void;
  required?: boolean;
}) {
  const t = useTranslations("adminAccessDebugger");
  return (
    <SearchPicker
      label={t("form.subjectUser")}
      placeholder={t("userSearch.placeholder")}
      hint={value?.detail}
      required={required}
      source={PEOPLE}
      value={value}
      onSelect={onSelect}
    />
  );
}
