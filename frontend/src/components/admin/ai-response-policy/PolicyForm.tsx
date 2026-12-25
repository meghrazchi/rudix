"use client";

import { Button } from "@/components/ui/Button";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { useState, type FormEvent } from "react";
import {
  type CitationMode,
  type NoAnswerBehavior,
  type StaleSourceBehavior,
} from "@/lib/api/ai-response-policy";
import {
  CITATION_MODE_LABELS,
  NO_ANSWER_LABELS,
  STALE_LABELS,
  type FormState,
} from "@/components/admin/ai-response-policy/policyShared";

export function PolicyForm({
  initial,
  onSubmit,
  onCancel,
  isPending,
  error,
}: {
  initial: FormState;
  onSubmit: (values: FormState) => void;
  onCancel: () => void;
  isPending: boolean;
  error: string | null;
}) {
  const [form, setForm] = useState<FormState>(initial);

  function handleChange(
    e: React.ChangeEvent<
      HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement
    >,
  ) {
    setForm((prev) => ({ ...prev, [e.target.name]: e.target.value }));
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    onSubmit(form);
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error && (
        <div className="border-app-danger bg-app-danger-soft text-app-danger rounded border p-3 text-sm">
          {error}
        </div>
      )}

      <div>
        <label className="text-app-ink mb-1 block text-sm font-medium">
          Policy Name *
        </label>
        <Input
          name="policy_name"
          value={form.policy_name}
          onChange={handleChange}
          required
          maxLength={128}
          placeholder="e.g. Enterprise Safety Policy"
        />
      </div>

      <div>
        <label className="text-app-ink mb-1 block text-sm font-medium">
          Description
        </label>
        <Textarea
          name="description"
          value={form.description}
          onChange={handleChange}
          rows={2}
          maxLength={1024}
          placeholder="Optional description"
        />
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div>
          <label className="text-app-ink mb-1 block text-sm font-medium">
            Citation Mode
          </label>
          <Select
            name="citation_mode"
            value={form.citation_mode}
            onChange={handleChange}
          >
            {(["required", "recommended", "disabled"] as CitationMode[]).map(
              (m) => (
                <option key={m} value={m}>
                  {CITATION_MODE_LABELS[m]}
                </option>
              ),
            )}
          </Select>
        </div>

        <div>
          <label className="text-app-ink mb-1 block text-sm font-medium">
            Low-confidence Behavior
          </label>
          <Select
            name="no_answer_behavior"
            value={form.no_answer_behavior}
            onChange={handleChange}
          >
            {(["refuse", "warn", "allow"] as NoAnswerBehavior[]).map((b) => (
              <option key={b} value={b}>
                {NO_ANSWER_LABELS[b]}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <label className="text-app-ink mb-1 block text-sm font-medium">
            Min. Confidence Threshold (0–1)
          </label>
          <Input
            name="min_confidence_threshold"
            value={form.min_confidence_threshold}
            onChange={handleChange}
            type="number"
            step="0.01"
            min="0"
            max="1"
            placeholder="e.g. 0.4 (leave blank to skip)"
          />
        </div>

        <div>
          <label className="text-app-ink mb-1 block text-sm font-medium">
            Stale Source Behavior
          </label>
          <Select
            name="stale_source_behavior"
            value={form.stale_source_behavior}
            onChange={handleChange}
          >
            {(["warn", "refuse", "ignore"] as StaleSourceBehavior[]).map(
              (b) => (
                <option key={b} value={b}>
                  {STALE_LABELS[b]}
                </option>
              ),
            )}
          </Select>
        </div>

        <div>
          <label className="text-app-ink mb-1 block text-sm font-medium">
            Min. Sources Required
          </label>
          <Input
            name="min_sources_required"
            value={form.min_sources_required}
            onChange={handleChange}
            type="number"
            min="0"
            placeholder="e.g. 1 (leave blank to skip)"
          />
        </div>

        <div>
          <label className="text-app-ink mb-1 block text-sm font-medium">
            Disclaimer Position
          </label>
          <Select
            name="disclaimer_position"
            value={form.disclaimer_position}
            onChange={handleChange}
          >
            <option value="prepend">Before answer</option>
            <option value="append">After answer</option>
          </Select>
        </div>
      </div>

      <div>
        <label className="text-app-ink mb-1 block text-sm font-medium">
          Blocked Topics{" "}
          <span className="text-app-ink-subtle font-normal">
            (comma-separated)
          </span>
        </label>
        <Input
          name="blocked_topics"
          value={form.blocked_topics}
          onChange={handleChange}
          placeholder="e.g. politics, gambling, medical advice"
        />
      </div>

      <div>
        <label className="text-app-ink mb-1 block text-sm font-medium">
          Allowed Topics{" "}
          <span className="text-app-ink-subtle font-normal">
            (comma-separated, leave blank to allow all)
          </span>
        </label>
        <Input
          name="allowed_topics"
          value={form.allowed_topics}
          onChange={handleChange}
          placeholder="e.g. product support, billing"
        />
      </div>

      <div>
        <label className="text-app-ink mb-1 block text-sm font-medium">
          Disclaimer Text
        </label>
        <Textarea
          name="disclaimer_text"
          value={form.disclaimer_text}
          onChange={handleChange}
          rows={2}
          maxLength={2048}
          placeholder="Text shown before or after every answer"
        />
      </div>

      <div>
        <label className="text-app-ink mb-1 block text-sm font-medium">
          Refusal Message
        </label>
        <Textarea
          name="refusal_message"
          value={form.refusal_message}
          onChange={handleChange}
          rows={2}
          maxLength={1024}
          placeholder="Message shown when a policy rule blocks an answer"
        />
      </div>

      <div className="flex justify-end gap-2 pt-2">
        <Button onClick={onCancel}>Cancel</Button>
        <Button type="submit" disabled={isPending} variant="primary">
          {isPending ? "Saving…" : "Save"}
        </Button>
      </div>
    </form>
  );
}
