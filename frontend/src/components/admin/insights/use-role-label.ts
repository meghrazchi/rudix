"use client";

import { useTranslations } from "next-intl";

/** Translated role name; an unknown (custom) role is shown as it is. */
export function useRoleLabel(): (role: string) => string {
  const t = useTranslations("appShell.roles");
  return (role) => {
    const key = role.replace(/_(\w)/g, (_, letter: string) =>
      letter.toUpperCase(),
    );
    return t.has(key) ? t(key) : role;
  };
}
