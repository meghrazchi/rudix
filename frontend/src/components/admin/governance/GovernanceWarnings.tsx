"use client";

import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";

/** Known warnings of the server; the server sends them as English text. */
const KNOWN = [
  ["changes", /^Side-effect tools are enabled/],
  ["exposure", /^MCP exposure is enabled/],
  ["servers", /^External MCP servers are configured/],
  ["noTools", /^No tools are allowlisted/],
  ["fallback", /^local_only_mode is enabled but/],
  ["logs", /^Local-only mode is active/],
] as const;

/** What the server finds wrong with the saved rules. */
export function GovernanceWarnings({
  warnings,
}: {
  warnings: readonly string[];
}) {
  const t = useTranslations("adminAgents.warnings");
  if (warnings.length === 0) return null;
  return (
    <Notice tone="warning">
      <ul className="space-y-1">
        {warnings.map((warning) => {
          const known = KNOWN.find(([, pattern]) => pattern.test(warning));
          return <li key={warning}>{known ? t(known[0]) : warning}</li>;
        })}
      </ul>
    </Notice>
  );
}
