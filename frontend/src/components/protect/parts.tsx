"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { protectErrorKey } from "@/components/protect/errors";
import { Badge, type BadgeTone } from "@/components/ui/Badge";
import { SectionState } from "@/components/ui/SectionState";
import type { Severity } from "@/lib/schemas/ai-security";

type LoadedQuery<T> = {
  data: T | undefined;
  error: unknown;
  refetch: () => unknown;
};

/** `SectionState` of a query; `children` gets the loaded data. */
export function QueryView<T>({
  query,
  children,
}: {
  query: LoadedQuery<T>;
  children: (data: T) => ReactNode;
}) {
  if (query.data !== undefined) return <>{children(query.data)}</>;
  return (
    <SectionState
      isLoading={!query.error}
      error={query.error}
      onRetry={() => void query.refetch()}
    >
      {null}
    </SectionState>
  );
}

/** Our words for a failed change: never a message from the backend. */
export function useChangeError(): (error: unknown) => string | null {
  const t = useTranslations("protect.errors");
  return (error) => (error ? t(protectErrorKey(error)) : null);
}

export function MutationError({ error }: { error: unknown }) {
  const message = useChangeError()(error);
  return message ? (
    <p role="alert" className="text-app-danger text-sm">
      {message}
    </p>
  ) : null;
}

/** Translates the validation key of a form field. */
export function useFieldError(): (key: string | undefined) => string | null {
  const t = useTranslations("protect.validation");
  return (key) => {
    if (!key) return null;
    return t.has(key) ? t(key) : t("invalid");
  };
}

const SEVERITY_TONE: Record<Severity, BadgeTone> = {
  low: "neutral",
  medium: "warning",
  high: "danger",
  critical: "danger",
};

export function SeverityBadge({ severity }: { severity: Severity }) {
  const t = useTranslations("protect.severity");
  return <Badge tone={SEVERITY_TONE[severity]}>{t(severity)}</Badge>;
}
