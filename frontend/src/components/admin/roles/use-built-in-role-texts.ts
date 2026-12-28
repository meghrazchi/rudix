"use client";

import { useCallback } from "react";
import { useTranslations } from "next-intl";

type RoleTexts = { role: string; label: string; description: string };

/** Name and description of a built-in role in the language of the reader. */
export function useBuiltInRoleTexts() {
  const names = useTranslations("appShell.roles");
  const descriptions = useTranslations("adminRoles.builtInDescriptions");
  return useCallback(
    <T extends RoleTexts>(role: T): T => {
      const key = role.role.replace(/_(\w)/g, (_, letter: string) =>
        letter.toUpperCase(),
      );
      // A role this version does not know keeps the texts of the server.
      if (!names.has(key) || !descriptions.has(key)) return role;
      return { ...role, label: names(key), description: descriptions(key) };
    },
    [names, descriptions],
  );
}
