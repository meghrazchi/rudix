"use client";

import { ToggleSwitch, MCP_ROLES } from "@/components/admin/mcp/mcpShared";
import {
  TagListEditor,
  NullableNumberInput,
} from "@/components/admin/mcp/McpInputs";

export function MCPTrustControlsSection({
  allowedResources,
  allowedPrompts,
  allowedCollections,
  allowedRoles,
  redactDocumentText,
  maxChunkChars,
  maxRequestBytes,
  maxResponseBytes,
  onChangeAllowedResources,
  onChangeAllowedPrompts,
  onChangeAllowedCollections,
  onChangeAllowedRoles,
  onChangeRedactDocumentText,
  onChangeMaxChunkChars,
  onChangeMaxRequestBytes,
  onChangeMaxResponseBytes,
}: {
  allowedResources: string[] | null;
  allowedPrompts: string[] | null;
  allowedCollections: string[] | null;
  allowedRoles: string[] | null;
  redactDocumentText: boolean;
  maxChunkChars: number | null;
  maxRequestBytes: number | null;
  maxResponseBytes: number | null;
  onChangeAllowedResources: (v: string[] | null) => void;
  onChangeAllowedPrompts: (v: string[] | null) => void;
  onChangeAllowedCollections: (v: string[] | null) => void;
  onChangeAllowedRoles: (v: string[] | null) => void;
  onChangeRedactDocumentText: (v: boolean) => void;
  onChangeMaxChunkChars: (v: number | null) => void;
  onChangeMaxRequestBytes: (v: number | null) => void;
  onChangeMaxResponseBytes: (v: number | null) => void;
}) {
  // Role checkboxes only render while the roles are restricted (a list).
  function toggleRole(current: string[], role: string, checked: boolean) {
    const next = checked
      ? [...current, role]
      : current.filter((r) => r !== role);
    onChangeAllowedRoles(next);
  }

  const rolesAreRestricted = allowedRoles !== null;

  return (
    <section className="border-app-border bg-app-surface rounded-lg border p-5">
      <h2 className="text-app-ink mb-1 text-base font-semibold">
        Trust and exposure controls
      </h2>
      <p className="text-app-ink-muted mb-5 text-sm">
        Restrict which MCP surfaces can be accessed and how much raw document
        content is allowed to flow through MCP responses.
      </p>

      <div className="space-y-6">
        {/* Document redaction */}
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-app-ink text-sm font-medium">
              Redact document text
            </p>
            <p className="text-app-ink-muted text-[13px]">
              When enabled, raw document content is replaced with a placeholder
              or truncated to the chunk char limit. Disable only for trusted
              internal clients.
            </p>
          </div>
          <ToggleSwitch
            id="mcp-redact-doc"
            checked={redactDocumentText}
            onChange={onChangeRedactDocumentText}
            ariaLabel="Redact document text"
          />
        </div>

        {!redactDocumentText && (
          <div className="border-app-danger bg-app-danger-soft text-app-danger rounded-lg border p-3 text-[13px]">
            Raw document text may be returned in MCP responses. Ensure this is
            intentional and clients are fully trusted.
          </div>
        )}

        {/* Allowed roles */}
        <div>
          <div className="mb-2 flex items-center justify-between">
            <div>
              <p className="text-app-ink text-sm font-medium">Allowed roles</p>
              <p className="text-app-ink-muted text-[13px]">
                Restrict MCP access to specific org roles. Leave unrestricted to
                allow all roles.
              </p>
            </div>
            <label className="text-app-ink-muted flex cursor-pointer items-center gap-1.5 text-[13px]">
              <input
                type="checkbox"
                className="app-focus accent-app-accent h-4 w-4 shrink-0"
                checked={!rolesAreRestricted}
                onChange={(e) =>
                  onChangeAllowedRoles(e.target.checked ? null : [...MCP_ROLES])
                }
              />
              Allow all roles
            </label>
          </div>
          {rolesAreRestricted && (
            <div className="flex flex-wrap gap-3">
              {MCP_ROLES.map((role) => {
                const checked = allowedRoles!.includes(role);
                return (
                  <label
                    key={role}
                    className="text-app-ink flex cursor-pointer items-center gap-1.5 text-sm"
                  >
                    <input
                      type="checkbox"
                      className="app-focus accent-app-accent h-4 w-4 shrink-0"
                      checked={checked}
                      onChange={(e) =>
                        toggleRole(allowedRoles!, role, e.target.checked)
                      }
                    />
                    <span className="capitalize">{role}</span>
                  </label>
                );
              })}
            </div>
          )}
        </div>

        {/* Resource / prompt / collection allowlists */}
        <TagListEditor
          label="Allowed resources"
          description="URI patterns for MCP resources clients may read. Use '*' suffix for prefix matching (e.g. rag://documents/*)."
          value={allowedResources}
          onChange={onChangeAllowedResources}
          placeholder="e.g. rag://documents/*"
        />

        <TagListEditor
          label="Allowed prompts"
          description="MCP prompt names clients are permitted to invoke. Null means all prompts are allowed."
          value={allowedPrompts}
          onChange={onChangeAllowedPrompts}
          placeholder="e.g. summarize"
        />

        <TagListEditor
          label="Allowed collections"
          description="Collection IDs or slugs accessible via MCP. Null means all collections are accessible."
          value={allowedCollections}
          onChange={onChangeAllowedCollections}
          placeholder="e.g. col-abc123"
        />

        {/* Size limits */}
        <NullableNumberInput
          label="Max chunk chars"
          description="Maximum characters returned per document chunk in MCP responses."
          value={maxChunkChars}
          onChange={onChangeMaxChunkChars}
          min={100}
          unit="characters"
        />

        <NullableNumberInput
          label="Max request bytes"
          description="Maximum MCP request payload size in bytes."
          value={maxRequestBytes}
          onChange={onChangeMaxRequestBytes}
          min={256}
          unit="bytes"
        />

        <NullableNumberInput
          label="Max response bytes"
          description="Maximum MCP response payload size in bytes."
          value={maxResponseBytes}
          onChange={onChangeMaxResponseBytes}
          min={256}
          unit="bytes"
        />
      </div>
    </section>
  );
}
