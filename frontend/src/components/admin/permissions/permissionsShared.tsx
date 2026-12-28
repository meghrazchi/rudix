"use client";

import { Check } from "lucide-react";
import { useTranslations } from "next-intl";

export const RESOURCE_TYPES = [
  "document",
  "collection",
  "connector",
  "connector_source_item",
  "citation",
  "graph_entity",
  "graph_evidence",
  "evaluation",
  "saved_answer",
  "knowledge_card",
  "api_key",
];

/** Actions a saved rule can name; older rules may have any of them. */
const ACTIONS = [
  "read_only",
  "manage",
  "sync",
  "export",
  "evaluate",
  "cite",
  "search",
];

/** What a new rule can name: allow and block rules by resource type (docs/22). */
const DOCUMENT_ACTIONS = ["read_only", "search", "cite", "export", "manage"];
const COLLECTION_ACTIONS = ["read_only", "search", "cite", "export"];
export const RULE_ACTIONS: Record<
  "grant" | "deny",
  Record<string, string[]>
> = {
  grant: { document: DOCUMENT_ACTIONS, collection: COLLECTION_ACTIONS },
  deny: {
    document: DOCUMENT_ACTIONS,
    collection: COLLECTION_ACTIONS,
    connector: ["read_only"],
  },
};

/** Actions the access checker can test. */
export const CHECK_ACTIONS = [
  "list",
  "view",
  "search",
  "chat",
  "cite",
  "create",
  "manage",
  "sync",
  "export",
  "evaluate",
  "delete",
];

const KNOWN_ACTIONS = new Set([...ACTIONS, ...CHECK_ACTIONS]);
const KNOWN_RESOURCES = new Set(RESOURCE_TYPES);

/** Resource types and actions in words; an unknown value stays as it is. */
export function useAccessWords() {
  const t = useTranslations("adminPermissions");
  return {
    resourceName: (type: string) =>
      KNOWN_RESOURCES.has(type) ? t(`resources.${type}`) : type,
    actionName: (action: string) =>
      KNOWN_ACTIONS.has(action) ? t(`actionNames.${action}`) : action,
  };
}

export function formatCategory(category: string): string {
  return category
    .split("_")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

export function groupByCategory(
  permissions: string[],
): Record<string, string[]> {
  const groups: Record<string, string[]> = {};
  for (const permission of permissions) {
    (groups[permission.split(":")[0]] ??= []).push(permission);
  }
  return groups;
}

/** A tick, a tick marked as changed, or nothing to see. */
export function PermissionMark({
  has,
  overridden,
}: {
  has: boolean;
  overridden: boolean;
}) {
  const t = useTranslations("adminPermissions");
  if (!has) return <span className="sr-only">{t("matrix.notGranted")}</span>;
  const label = overridden
    ? t("matrix.grantedOverridden")
    : t("matrix.granted");
  return (
    <span title={label} className="inline-flex items-center gap-0.5">
      <Check aria-hidden="true" className="text-app-ink h-4 w-4" />
      {overridden ? (
        <span aria-hidden="true" className="text-app-warning font-semibold">
          *
        </span>
      ) : null}
      <span className="sr-only">{label}</span>
    </span>
  );
}
