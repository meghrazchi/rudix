"use client";

import { Input } from "@/components/ui/Input";
import { useState } from "react";
import { MCP_DOC_CAPABILITIES } from "@/components/admin/mcp/mcpShared";

export function CapabilitiesEditor({
  role,
  value,
  onChange,
}: {
  role: string;
  value: string[] | null;
  onChange: (v: string[] | null) => void;
}) {
  const [useDefault, setUseDefault] = useState(value === null);
  const [caps, setCaps] = useState<string[]>(
    value ?? MCP_DOC_CAPABILITIES.slice(0, 5),
  );
  const [newCap, setNewCap] = useState("");

  function toggleDefault(toDefault: boolean) {
    setUseDefault(toDefault);
    onChange(toDefault ? null : caps);
  }

  function addCap() {
    const trimmed = newCap.trim().toLowerCase();
    if (!trimmed || caps.includes(trimmed)) return;
    const next = [...caps, trimmed];
    setCaps(next);
    onChange(next);
    setNewCap("");
  }

  function removeCap(cap: string) {
    const next = caps.filter((c) => c !== cap);
    setCaps(next);
    onChange(next);
  }

  return (
    <div className="border-app-border rounded-lg border p-4">
      <div className="mb-3 flex items-center justify-between">
        <p className="text-app-ink text-sm font-medium capitalize">{role}</p>
        <label className="text-app-ink-muted flex cursor-pointer items-center gap-1.5 text-[13px]">
          <input
            type="checkbox"
            className="app-focus accent-app-accent h-4 w-4 shrink-0"
            checked={useDefault}
            onChange={(e) => toggleDefault(e.target.checked)}
          />
          Use server default
        </label>
      </div>

      {!useDefault && (
        <>
          <div className="mb-2 flex flex-wrap gap-1">
            {caps.map((cap) => (
              <span
                key={cap}
                className="text-app-ink flex items-center gap-1 text-[13px]"
              >
                {cap}
                <button
                  type="button"
                  onClick={() => removeCap(cap)}
                  className="app-focus text-app-ink-muted hover:text-app-danger ms-0.5 rounded"
                  aria-label={`Remove ${cap}`}
                >
                  ×
                </button>
              </span>
            ))}
            {caps.length === 0 && (
              <span className="text-app-ink-muted text-[13px]">
                No capabilities — this role cannot use MCP tools.
              </span>
            )}
          </div>
          <div className="flex gap-2">
            <Input
              type="text"
              value={newCap}
              onChange={(e) => setNewCap(e.target.value)}
              onKeyDown={(e) =>
                e.key === "Enter" && (e.preventDefault(), addCap())
              }
              placeholder="e.g. chat.answer"
              className="flex-1"
            />
            <button
              type="button"
              onClick={addCap}
              className="app-focus bg-app-subtle text-app-accent hover:bg-app-subtle rounded px-3 py-1 text-[13px] font-medium"
            >
              Add
            </button>
          </div>
          <div className="mt-2 flex flex-wrap gap-1">
            {MCP_DOC_CAPABILITIES.map((cap) => (
              <button
                key={cap}
                type="button"
                onClick={() => {
                  const next = [...caps, cap];
                  setCaps(next);
                  onChange(next);
                }}
                disabled={caps.includes(cap)}
                className="app-focus bg-app-surface text-app-ink-muted hover:bg-app-subtle rounded px-2 py-0.5 text-[13px] disabled:opacity-40"
              >
                {cap}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
