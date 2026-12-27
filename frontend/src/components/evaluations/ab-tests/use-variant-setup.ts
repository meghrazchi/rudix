"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import type { AbVariantResponse } from "@/lib/api/ab-testing";
import { listPromptTemplates } from "@/lib/api/prompt-templates";
import { listRagProfiles } from "@/lib/api/rag-profiles";

/** What is different about a variant, by the names people gave the things. */
export function useVariantSetup(): (variant: AbVariantResponse) => string {
  const t = useTranslations("evaluations.abTest.setups");
  const searches = useQuery({
    queryKey: ["evaluations", "variant-options", "search"],
    queryFn: () => listRagProfiles({ limit: 100 }),
  });
  const prompts = useQuery({
    queryKey: ["evaluations", "variant-options", "prompts"],
    queryFn: () => listPromptTemplates({ limit: 100 }),
  });
  return (variant) => {
    const parts: string[] = [];
    if (variant.rag_profile_id) {
      const search = searches.data?.items.find(
        (item) => item.profile_id === variant.rag_profile_id,
      );
      parts.push(search ? t("search", { name: search.name }) : t("ownSearch"));
    }
    if (variant.model_profile_key) {
      parts.push(t("model", { name: variant.model_profile_key }));
    }
    if (variant.prompt_template_version_id) {
      const prompt = prompts.data?.items.find(
        (item) => item.active_version_id === variant.prompt_template_version_id,
      );
      parts.push(prompt ? t("prompt", { name: prompt.name }) : t("ownPrompt"));
    }
    return parts.length ? parts.join(", ") : t("standard");
  };
}
