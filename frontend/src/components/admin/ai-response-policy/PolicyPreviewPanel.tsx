"use client";

import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import {
  previewAiResponsePolicy,
  type AiResponsePolicyResponse,
} from "@/lib/api/ai-response-policy";
import { getApiErrorMessage } from "@/lib/api/errors";
import { OutcomeChip } from "@/components/admin/ai-response-policy/policyShared";

export function PolicyPreviewPanel({
  policy,
}: {
  policy: AiResponsePolicyResponse;
}) {
  const [question, setQuestion] = useState("");
  const [confidenceScore, setConfidenceScore] = useState("0.8");
  const [citationCount, setCitationCount] = useState("1");
  const [staleCount, setStaleCount] = useState("0");
  const [error, setError] = useState<string | null>(null);

  const previewMutation = useMutation({
    mutationFn: () =>
      previewAiResponsePolicy({
        question,
        confidence_score: parseFloat(confidenceScore),
        citation_count: parseInt(citationCount, 10),
        stale_source_count: parseInt(staleCount, 10),
        policy_id: policy.policy_id,
      }),
    onError: (err) => setError(getApiErrorMessage(err)),
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    previewMutation.mutate();
  }

  return (
    <div className="space-y-4">
      <p className="text-app-ink-muted text-sm">
        Simulate how <strong>{policy.policy_name}</strong> evaluates a
        hypothetical chat scenario — no live data is affected.
      </p>
      <form onSubmit={handleSubmit} className="space-y-3">
        {error && (
          <div className="border-app-danger bg-app-danger-soft text-app-danger rounded border p-3 text-sm">
            {error}
          </div>
        )}
        <div>
          <label className="text-app-ink mb-1 block text-sm font-medium">
            Question *
          </label>
          <Input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            required
            maxLength={1024}
            placeholder="e.g. What are the payment options?"
          />
        </div>
        <div className="grid grid-cols-3 gap-3">
          <div>
            <label className="text-app-ink-muted mb-1 block text-[13px] font-medium">
              Confidence (0–1)
            </label>
            <Input
              value={confidenceScore}
              onChange={(e) => setConfidenceScore(e.target.value)}
              type="number"
              step="0.01"
              min="0"
              max="1"
            />
          </div>
          <div>
            <label className="text-app-ink-muted mb-1 block text-[13px] font-medium">
              Citations
            </label>
            <Input
              value={citationCount}
              onChange={(e) => setCitationCount(e.target.value)}
              type="number"
              min="0"
            />
          </div>
          <div>
            <label className="text-app-ink-muted mb-1 block text-[13px] font-medium">
              Stale sources
            </label>
            <Input
              value={staleCount}
              onChange={(e) => setStaleCount(e.target.value)}
              type="number"
              min="0"
            />
          </div>
        </div>
        <Button
          type="submit"
          disabled={previewMutation.isPending}
          variant="primary"
        >
          {previewMutation.isPending ? "Simulating…" : "Run Preview"}
        </Button>
      </form>

      {previewMutation.data && (
        <div className="border-app-border bg-app-subtle mt-4 space-y-2 rounded border p-4">
          <div className="flex items-center gap-2">
            <span className="text-app-ink text-sm font-medium">Outcome:</span>
            <OutcomeChip outcome={previewMutation.data.outcome} />
            <span className="text-app-ink-subtle text-[13px]">
              via {previewMutation.data.policy_source}
            </span>
          </div>
          {previewMutation.data.violated_rules.length > 0 && (
            <div>
              <p className="text-app-ink-muted text-[13px] font-medium">
                Violated rules:
              </p>
              <ul className="mt-1 space-y-0.5">
                {previewMutation.data.violated_rules.map((r) => (
                  <li key={r} className="text-app-danger text-[13px]">
                    • {r}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {previewMutation.data.warning_flags.length > 0 && (
            <div>
              <p className="text-app-ink-muted text-[13px] font-medium">
                Warnings:
              </p>
              <ul className="mt-1 space-y-0.5">
                {previewMutation.data.warning_flags.map((f) => (
                  <li key={f} className="text-app-warning text-[13px]">
                    • {f}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {previewMutation.data.refusal_message && (
            <p className="text-app-ink text-[13px]">
              <span className="font-medium">Refusal message:</span>{" "}
              {previewMutation.data.refusal_message}
            </p>
          )}
          {previewMutation.data.disclaimer_text && (
            <p className="text-app-ink text-[13px]">
              <span className="font-medium">Disclaimer:</span>{" "}
              {previewMutation.data.disclaimer_text}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main page
// ---------------------------------------------------------------------------
