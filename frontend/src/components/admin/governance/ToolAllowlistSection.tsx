import type {
  GovernancePolicyResponse,
  GovernancePolicyState,
} from "@/lib/api/admin-governance";

export function ToolAllowlistSection({
  policy,
  tools,
  onAllowedToolsChange,
}: {
  policy: GovernancePolicyState;
  tools: GovernancePolicyResponse["tool_catalog"];
  onAllowedToolsChange: (next: string[]) => void;
}) {
  return (
    <section className="border-app-border bg-app-surface rounded-lg border p-5">
      <h2 className="text-app-ink text-lg font-semibold">Tool allowlist</h2>
      <p className="text-app-ink-muted mt-1 text-sm">
        Only selected tools are available to the organization agent runtime.
      </p>
      <div className="mt-3 grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {tools.map((tool) => {
          const selected = policy.allowed_tool_names.includes(tool.name);
          const isSideEffect = tool.effect_policy === "side_effect";
          return (
            <label
              key={tool.name}
              className="border-app-border flex items-start gap-2 rounded-lg border p-3"
            >
              <input
                type="checkbox"
                checked={selected}
                onChange={(event) => {
                  const next = event.target.checked
                    ? [...policy.allowed_tool_names, tool.name]
                    : policy.allowed_tool_names.filter(
                        (name) => name !== tool.name,
                      );
                  onAllowedToolsChange([...new Set(next)]);
                }}
              />
              <span className="min-w-0">
                <span className="text-app-ink block text-sm font-semibold">
                  {tool.name}
                </span>
                <span className="text-app-ink-muted block text-[13px]">
                  {tool.capability}
                </span>
                <span
                  className={`mt-1 inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                    isSideEffect
                      ? "bg-app-danger-soft text-app-danger"
                      : "bg-app-success-soft text-app-success"
                  }`}
                >
                  {tool.effect_policy}
                </span>
              </span>
            </label>
          );
        })}
      </div>
    </section>
  );
}
