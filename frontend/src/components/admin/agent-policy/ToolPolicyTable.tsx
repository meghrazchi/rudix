"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import type {
  OrgToolPolicyOverride,
  ToolPolicyOverrideState,
} from "@/lib/api/admin-agent-policy";
import { ToolPolicyOverrideForm } from "./ToolPolicyOverrideForm";

export function ToolPolicyTable({
  resolvedTools,
  overrideByName,
  onSave,
  onDelete,
  isSaving,
}: {
  resolvedTools: ToolPolicyOverrideState[];
  overrideByName: Record<string, OrgToolPolicyOverride>;
  onSave: (toolName: string, draft: Partial<OrgToolPolicyOverride>) => void;
  onDelete: (toolName: string) => void;
  isSaving: boolean;
}) {
  const t = useTranslations("agentWorkspace.policy");
  const [editing, setEditing] = useState<string | null>(null);

  return (
    <section className="border-app-border bg-app-surface rounded-lg border p-5">
      <h2 className="text-app-ink text-lg font-semibold">
        Per-tool policy overrides
      </h2>
      <p className="text-app-ink-muted mt-1 text-sm">
        Override default tool settings for this organization. Blank fields
        inherit the tool spec default.
      </p>
      <div className="mt-4 overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-app-border text-app-ink-muted border-b text-[13px] font-semibold">
              <th className="py-2 text-start">Tool</th>
              <th className="py-2 text-start">Enabled</th>
              <th className="py-2 text-start">Approval required</th>
              <th className="py-2 text-start">Roles</th>
              <th className="py-2 text-start">Max calls</th>
              <th className="py-2 text-start">{t("specTokens")}</th>
              <th className="py-2 text-start">Overridden</th>
              <th className="py-2" />
            </tr>
          </thead>
          <tbody>
            {resolvedTools.map((tool) => {
              const isEditing = editing === tool.tool_name;
              return (
                <tr
                  key={tool.tool_name}
                  className="border-app-border border-b last:border-0"
                >
                  {isEditing ? (
                    <td colSpan={8} className="py-3">
                      <ToolPolicyOverrideForm
                        toolName={tool.tool_name}
                        existing={overrideByName[tool.tool_name] ?? null}
                        resolved={tool}
                        onSave={(draft) => {
                          onSave(tool.tool_name, draft);
                          setEditing(null);
                        }}
                        onDelete={() => {
                          onDelete(tool.tool_name);
                          setEditing(null);
                        }}
                        onCancel={() => setEditing(null)}
                        isSaving={isSaving}
                      />
                    </td>
                  ) : (
                    <>
                      <td className="text-app-ink py-2 pe-4 font-mono text-[13px]">
                        {tool.tool_name}
                      </td>
                      <td className="py-2 pe-4">
                        <span
                          className={`inline-block h-2.5 w-2.5 rounded-full ${
                            tool.enabled ? "bg-app-success" : "bg-app-danger"
                          }`}
                        />
                      </td>
                      <td className="text-app-ink-muted py-2 pe-4">
                        {tool.approval_required ? "Yes" : "No"}
                      </td>
                      <td className="text-app-ink-muted py-2 pe-4">
                        {tool.required_roles.join(", ")}
                      </td>
                      <td className="text-app-ink-muted py-2 pe-4">
                        {tool.max_calls_per_run}
                      </td>
                      <td className="text-app-ink-muted py-2 pe-4">
                        {tool.spec_tokens == null ? (
                          <span className="text-app-ink-subtle text-[13px]">
                            {t("noSpec")}
                          </span>
                        ) : (
                          <span
                            className={
                              tool.within_spec_budget
                                ? "text-app-success"
                                : "text-app-danger"
                            }
                            title={
                              tool.within_spec_budget
                                ? t("withinBudget")
                                : t("overBudget")
                            }
                          >
                            {tool.spec_tokens}
                          </span>
                        )}
                      </td>
                      <td className="py-2 pe-4">
                        {tool.is_overridden ? (
                          <span className="bg-app-accent-soft text-app-accent rounded px-1.5 py-0.5 text-[13px] font-semibold">
                            Custom
                          </span>
                        ) : (
                          <span className="text-app-ink-subtle text-[13px]">
                            Default
                          </span>
                        )}
                      </td>
                      <td className="py-2 text-end">
                        <button
                          onClick={() => setEditing(tool.tool_name)}
                          className="app-focus text-app-ink-muted hover:bg-app-subtle rounded px-2 py-1 text-[13px] font-medium"
                        >
                          Edit
                        </button>
                      </td>
                    </>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
