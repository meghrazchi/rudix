"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { getSourceAccessCounts } from "@/lib/api/account-links";
import { queryKeys } from "@/lib/api/query";

/**
 * Tells admins that members can link their own account of this source, and how
 * many did. A hint only: while it loads, fails or does not apply, it is absent.
 */
export function LinkedPeople({ connectionId }: { connectionId: string }) {
  const t = useTranslations("connectors.detail.linkedPeople");
  const { data } = useQuery({
    queryKey: queryKeys.connectorSourceAccess(connectionId),
    queryFn: () => getSourceAccessCounts(connectionId),
  });
  if (!data?.offers_links || data.policy !== "enforced") return null;
  return (
    <section aria-labelledby="linked-people-title" className="text-sm">
      <h2
        id="linked-people-title"
        className="text-app-ink mb-1 text-base font-semibold"
      >
        {t("title")}
      </h2>
      <p className="text-app-ink">
        {t("count", { count: data.people_linked })}
      </p>
      <p className="text-app-ink-muted mt-1">{t("hint")}</p>
    </section>
  );
}
