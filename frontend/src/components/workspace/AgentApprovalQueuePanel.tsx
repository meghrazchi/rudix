"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import {
  StatusText,
  type StatusTextTone,
} from "@/components/documents/StatusText";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Textarea } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import { RowList } from "@/components/workspace/tasks/TaskParts";
import {
  commentAgentRunApproval,
  decideAgentRunApproval,
  listAgentApprovals,
  type AgentApprovalQueueItem,
} from "@/lib/api/agent";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";

const QUEUE_POLL_INTERVAL_MS = 5_000;
const QUEUE_LIMIT = 20;
const URGENT_MS = 120_000;

const RISK_TONE: Record<string, StatusTextTone> = {
  critical: "danger",
  high: "warning",
};

const DECISIONS = [
  { status: "approved", label: "approval.approve", busy: "queue.approving" },
  {
    status: "changes_requested",
    label: "queue.requestChanges",
    busy: "queue.requesting",
  },
  { status: "rejected", label: "approval.reject", busy: "queue.rejecting" },
] as const;

type Decision = (typeof DECISIONS)[number]["status"];

function RiskLevel({ level }: { level: string }) {
  const t = useTranslations("agentWorkspace.risk");
  const key = level.toLowerCase();
  return (
    <StatusText
      tone={RISK_TONE[key] ?? "neutral"}
      label={t.has(key) ? t(key) : level}
    />
  );
}

function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(id);
  }, []);
  return now;
}

function Expiry({ expiresAt }: { expiresAt: string }) {
  const t = useTranslations("agentWorkspace.queue");
  const left = new Date(expiresAt).getTime() - useNow();
  if (left <= 0) return <StatusText tone="danger" label={t("expired")} />;
  return (
    <span
      className={clsx(
        "text-sm",
        left < URGENT_MS ? "text-app-danger" : "text-app-ink-subtle",
      )}
    >
      {t("expiresIn", {
        minutes: Math.floor(left / 60_000),
        seconds: Math.floor((left % 60_000) / 1000),
      })}
    </span>
  );
}

function CommentForm({
  item,
  onPosted,
  onCancel,
}: {
  item: AgentApprovalQueueItem;
  onPosted: () => void;
  onCancel: () => void;
}) {
  const t = useTranslations("agentWorkspace");
  const [comment, setComment] = useState("");
  const post = useMutation({
    mutationFn: () =>
      commentAgentRunApproval(
        item.agent_run_id,
        item.approval_id,
        comment.trim(),
      ),
    onSuccess: onPosted,
  });
  return (
    <div className="mt-3 max-w-2xl space-y-2">
      <Field
        hideLabel
        label={t("queue.comment")}
        error={post.isError ? getApiErrorMessage(post.error) : null}
      >
        <Textarea
          rows={2}
          maxLength={1000}
          value={comment}
          placeholder={t("queue.commentPlaceholder")}
          onChange={(event) => setComment(event.target.value)}
        />
      </Field>
      <div className="flex justify-end gap-2">
        <Button size="sm" variant="ghost" onClick={onCancel}>
          {t("cancel")}
        </Button>
        <Button
          size="sm"
          loading={post.isPending}
          disabled={!comment.trim()}
          onClick={() => post.mutate()}
        >
          {t(post.isPending ? "queue.posting" : "queue.postComment")}
        </Button>
      </div>
    </div>
  );
}

function ApprovalRow({ item }: { item: AgentApprovalQueueItem }) {
  const t = useTranslations("agentWorkspace");
  const queryClient = useQueryClient();
  const [reason, setReason] = useState("");
  const [showReason, setShowReason] = useState(false);
  const [comment, setComment] = useState<"closed" | "open" | "sent">("closed");

  const invalidate = () => {
    void queryClient.invalidateQueries({
      queryKey: queryKeys.agent.approvals(),
    });
    void queryClient.invalidateQueries({
      queryKey: queryKeys.agent.run(item.agent_run_id),
    });
  };

  const decide = useMutation({
    mutationFn: (status: Decision) =>
      decideAgentRunApproval(item.agent_run_id, item.approval_id, {
        status,
        reason: reason.trim() || null,
      }),
    onSuccess: () => {
      setReason("");
      setShowReason(false);
      invalidate();
    },
  });

  return (
    <li className="py-4 text-sm">
      <p className="text-app-ink">
        {item.request_summary ?? t("approval.required")}
      </p>
      <div className="text-app-ink-subtle mt-1 flex flex-wrap items-center gap-x-4 gap-y-1">
        {item.risk_level ? <RiskLevel level={item.risk_level} /> : null}
        {item.tool_name ? (
          <bdi className="font-mono text-xs">{item.tool_name}</bdi>
        ) : null}
        {item.expires_at ? <Expiry expiresAt={item.expires_at} /> : null}
        {item.run_objective ? (
          <span>
            {t("queue.run")}: <bdi>{item.run_objective}</bdi>
          </span>
        ) : null}
      </div>

      {showReason ? (
        <div className="mt-3 max-w-2xl">
          <Field hideLabel label={t("queue.reasonOptional")}>
            <Textarea
              rows={2}
              maxLength={600}
              value={reason}
              placeholder={t("queue.reasonOptional")}
              onChange={(event) => setReason(event.target.value)}
            />
          </Field>
        </div>
      ) : null}

      <div className="mt-3 flex flex-wrap gap-2">
        {DECISIONS.map(({ status, label, busy }) => (
          <Button
            key={status}
            size="sm"
            aria-label={t(label)}
            disabled={decide.isPending}
            onClick={() => {
              if (status !== "approved") setShowReason(true);
              decide.mutate(status);
            }}
          >
            {t(decide.isPending && decide.variables === status ? busy : label)}
          </Button>
        ))}
        {showReason ? null : (
          <Button size="sm" variant="ghost" onClick={() => setShowReason(true)}>
            {t("queue.addReason")}
          </Button>
        )}
        <Button
          size="sm"
          variant="ghost"
          aria-label={t("queue.addComment")}
          disabled={decide.isPending}
          onClick={() => setComment(comment === "open" ? "closed" : "open")}
        >
          {t("queue.comment")}
        </Button>
      </div>

      {decide.isError ? (
        <p role="alert" className="text-app-danger mt-2">
          {getApiErrorMessage(decide.error)}
        </p>
      ) : null}
      {comment === "open" ? (
        <CommentForm
          item={item}
          onCancel={() => setComment("closed")}
          onPosted={() => {
            setComment("sent");
            invalidate();
          }}
        />
      ) : null}
      {comment === "sent" ? (
        <p role="status" className="text-app-ink-muted mt-2">
          {t("queue.commentPosted")}
        </p>
      ) : null}
    </li>
  );
}

/** Everything in the organization that waits for a decision. */
export function AgentApprovalQueuePanel() {
  const t = useTranslations("agentWorkspace.queue");
  const interval = useRealtimeAwareInterval(QUEUE_POLL_INTERVAL_MS);
  const query = useQuery({
    queryKey: queryKeys.agent.approvals({
      status: "pending",
      limit: QUEUE_LIMIT,
    }),
    queryFn: () =>
      listAgentApprovals({ status: "pending", limit: QUEUE_LIMIT }),
    refetchInterval: interval,
    refetchIntervalInBackground: false,
  });
  const items = query.data?.approvals ?? [];

  return (
    <section aria-label={t("title")}>
      <h2 className="text-app-ink mb-1 flex items-baseline gap-2 text-sm font-medium">
        {t("title")}
        {items.length > 0 ? (
          <span className="text-app-ink-subtle font-normal">
            {query.data!.total}
          </span>
        ) : null}
      </h2>
      <SectionState
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        skeleton={
          <p role="status" className="text-app-ink-muted text-sm">
            {t("loading")}
          </p>
        }
      >
        {items.length > 0 ? (
          <div className="pt-1">
            <RowList>
              {items.map((item) => (
                <ApprovalRow key={item.approval_id} item={item} />
              ))}
            </RowList>
          </div>
        ) : (
          <p className="text-app-ink-muted text-sm">{t("emptyTitle")}</p>
        )}
      </SectionState>
    </section>
  );
}
