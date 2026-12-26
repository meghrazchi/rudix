"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { listModelCredentials } from "@/lib/api/model-credentials";
import { queryKeys } from "@/lib/api/query";
import { MODEL_CREDENTIAL_PROVIDERS } from "@/lib/schemas/model-credentials";
import { usePermissions } from "@/lib/use-permissions";

/**
 * Shows which key a provider's calls use: the organization's own key or the
 * platform key. Owners only (the key list is owner-only); renders nothing for
 * other roles, for providers without organization keys, and on any error.
 */
export function ModelKeySourceHint({
  provider,
  className,
}: {
  provider: string | null | undefined;
  className?: string;
}) {
  const t = useTranslations("adminModelKeys.keySource");
  const { hasPermission } = usePermissions();
  const known = (MODEL_CREDENTIAL_PROVIDERS as readonly string[]).includes(
    provider ?? "",
  );
  const query = useQuery({
    queryKey: queryKeys.modelCredentials.list,
    queryFn: listModelCredentials,
    enabled: known && hasPermission("model_credentials:view"),
    retry: false,
  });

  if (!known || !query.data) return null;
  const row = query.data.items.find((item) => item.provider === provider);
  let text: string;
  if (row?.status === "active") {
    text = t("organization", { last4: row.last4 });
  } else if (row) {
    // Mirrors the resolver: an invalid own key blocks the provider, no fallback.
    text = t("invalid");
  } else if (
    query.data.own_keys_only ||
    !query.data.platform_key_fallback_enabled
  ) {
    text = t("missing");
  } else {
    text = t("platform");
  }
  return (
    <p
      className={className ?? "text-app-ink-muted mt-1 text-[13px]"}
      role="note"
    >
      {text}
    </p>
  );
}
