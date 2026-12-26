"use client";

import { useTranslations } from "next-intl";

import { Checkbox } from "@/components/ui/Checkbox";

const SCOPE_KEYS: Record<string, string> = {
  "documents:read": "documentsRead",
  "documents:write": "documentsWrite",
  "collections:read": "collectionsRead",
  "collections:write": "collectionsWrite",
  "chat:write": "chatWrite",
  "evaluations:run": "evaluationsRun",
  "evaluations:manage": "evaluationsManage",
  "quality_gates:run": "qualityGatesRun",
  "webhooks:manage": "webhooksManage",
  "connectors:manage": "connectorsManage",
};

/** What a key or account may do, in words; an unknown scope stays as it is. */
export function useScopeName() {
  const t = useTranslations("adminApiKeys.scopeLabels");
  return (scope: string) => (SCOPE_KEYS[scope] ? t(SCOPE_KEYS[scope]) : scope);
}

/** Check boxes to choose what a new key or account may do. */
export function ScopeFields({
  legend,
  hint,
  scopes,
  selected,
  onChange,
}: {
  legend: string;
  hint: string;
  scopes: readonly string[];
  selected: ReadonlySet<string>;
  onChange: (selected: ReadonlySet<string>) => void;
}) {
  const scopeName = useScopeName();
  return (
    <fieldset>
      <legend className="text-app-ink mb-1 text-sm font-medium">
        {legend}
      </legend>
      <p className="text-app-ink-subtle mb-3 text-sm">{hint}</p>
      <div className="space-y-2.5">
        {scopes.map((scope) => (
          <Checkbox
            key={scope}
            label={scopeName(scope)}
            checked={selected.has(scope)}
            onChange={(event) => {
              const next = new Set(selected);
              if (event.target.checked) next.add(scope);
              else next.delete(scope);
              onChange(next);
            }}
          />
        ))}
      </div>
    </fieldset>
  );
}
