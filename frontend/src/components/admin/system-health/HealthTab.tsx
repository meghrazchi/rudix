"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";

type Refreshable = {
  error: unknown;
  isFetching: boolean;
  refetch: () => Promise<unknown>;
};

/** Frame of the system health tabs: access, controls and "Refresh". */
export function HealthTab({
  allowed,
  queries,
  controls,
  children,
}: {
  allowed: boolean;
  queries: readonly Refreshable[];
  controls?: ReactNode;
  children: ReactNode;
}) {
  const t = useTranslations("systemHealth");
  const refused = queries.find(({ error }) => isForbiddenError(error));
  return (
    <div className="space-y-6 px-4 py-6 lg:px-8">
      {!allowed || refused ? (
        <ForbiddenState
          title={t("restricted")}
          description={t("restrictedHint")}
          requestId={extractRequestIdFromError(refused?.error)}
        />
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            {controls}
            <Button
              variant="ghost"
              className="ms-auto"
              loading={queries.some(({ isFetching }) => isFetching)}
              onClick={() => queries.forEach((query) => void query.refetch())}
            >
              {t("refresh")}
            </Button>
          </div>
          {children}
        </>
      )}
    </div>
  );
}
