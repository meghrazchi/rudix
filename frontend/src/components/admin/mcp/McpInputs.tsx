"use client";

import { Input } from "@/components/ui/Input";
import { useState } from "react";

export function TagListEditor({
  label,
  description,
  value,
  onChange,
  placeholder,
}: {
  label: string;
  description: string;
  value: string[] | null;
  onChange: (v: string[] | null) => void;
  placeholder?: string;
}) {
  const [useDefault, setUseDefault] = useState(value === null);
  const [tags, setTags] = useState<string[]>(value ?? []);
  const [input, setInput] = useState("");

  function toggleDefault(toDefault: boolean) {
    setUseDefault(toDefault);
    onChange(toDefault ? null : tags);
  }

  function addTag() {
    const trimmed = input.trim().toLowerCase();
    if (!trimmed || tags.includes(trimmed)) return;
    const next = [...tags, trimmed];
    setTags(next);
    onChange(next);
    setInput("");
  }

  function removeTag(tag: string) {
    const next = tags.filter((t) => t !== tag);
    setTags(next);
    onChange(next);
  }

  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <div>
          <p className="text-app-ink text-sm font-medium">{label}</p>
          <p className="text-app-ink-muted text-[13px]">{description}</p>
        </div>
        <label className="text-app-ink-muted flex cursor-pointer items-center gap-1.5 text-[13px]">
          <input
            type="checkbox"
            className="app-focus accent-app-accent h-4 w-4 shrink-0"
            checked={useDefault}
            onChange={(e) => toggleDefault(e.target.checked)}
          />
          Allow all (no restriction)
        </label>
      </div>
      {!useDefault && (
        <div className="border-app-border rounded-lg border p-3">
          <div className="mb-2 flex flex-wrap gap-1">
            {tags.map((tag) => (
              <span
                key={tag}
                className="text-app-ink flex items-center gap-1 text-[13px]"
              >
                {tag}
                <button
                  type="button"
                  onClick={() => removeTag(tag)}
                  className="app-focus text-app-ink-muted hover:text-app-danger ms-0.5 rounded"
                  aria-label={`Remove ${tag}`}
                >
                  ×
                </button>
              </span>
            ))}
            {tags.length === 0 && (
              <span className="text-app-ink-muted text-[13px]">
                Empty — nothing is allowed for this field.
              </span>
            )}
          </div>
          <div className="flex gap-2">
            <Input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) =>
                e.key === "Enter" && (e.preventDefault(), addTag())
              }
              placeholder={placeholder ?? "Enter value and press Enter"}
              className="flex-1"
            />
            <button
              type="button"
              onClick={addTag}
              className="app-focus bg-app-subtle text-app-accent hover:bg-app-subtle rounded px-3 py-1 text-[13px] font-medium"
            >
              Add
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export function NullableNumberInput({
  label,
  description,
  value,
  onChange,
  min,
  unit,
}: {
  label: string;
  description: string;
  value: number | null;
  onChange: (v: number | null) => void;
  min: number;
  unit?: string;
}) {
  const hasLimit = value !== null;
  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <div>
          <p className="text-app-ink text-sm font-medium">{label}</p>
          <p className="text-app-ink-muted text-[13px]">{description}</p>
        </div>
        <label className="text-app-ink-muted flex cursor-pointer items-center gap-1.5 text-[13px]">
          <input
            type="checkbox"
            className="app-focus accent-app-accent h-4 w-4 shrink-0"
            checked={!hasLimit}
            onChange={(e) => onChange(e.target.checked ? null : min)}
          />
          No limit
        </label>
      </div>
      {hasLimit && (
        <div className="flex items-center gap-2">
          <Input
            type="number"
            min={min}
            value={value}
            onChange={(e) => onChange(Number(e.target.value))}
            className="w-40"
          />
          {unit && (
            <span className="text-app-ink-muted text-[13px]">{unit}</span>
          )}
        </div>
      )}
    </div>
  );
}
