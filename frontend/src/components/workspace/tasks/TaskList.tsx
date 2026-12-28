"use client";

import clsx from "clsx";
import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/documents/RelativeDate";
import { TaskStatus } from "@/components/workspace/tasks/TaskParts";
import type { AgentRunListItem } from "@/lib/api/agent";

/** The latest tasks; the open one is marked. */
export function TaskList({
  runs,
  total,
  selectedRunId,
  onSelect,
}: {
  runs: AgentRunListItem[];
  total: number;
  selectedRunId: string | null;
  onSelect: (runId: string) => void;
}) {
  const t = useTranslations("agentWorkspace");
  return (
    <nav aria-label={t("recentRuns")}>
      <div className="mb-2 flex items-baseline justify-between gap-2 px-3">
        <h2 className="text-app-ink text-sm font-medium">{t("recentRuns")}</h2>
        <span className="text-app-ink-subtle text-sm">
          {t("total", { count: total })}
        </span>
      </div>
      <ul className="space-y-0.5">
        {runs.map((run) => {
          const isSelected = run.run_id === selectedRunId;
          return (
            <li key={run.run_id}>
              <button
                type="button"
                aria-current={isSelected ? "true" : undefined}
                onClick={() => onSelect(run.run_id)}
                className={clsx(
                  "app-focus block w-full rounded-lg px-3 py-2 text-start text-sm",
                  isSelected ? "bg-app-accent-soft" : "hover:bg-app-subtle",
                )}
              >
                <bdi className="text-app-ink line-clamp-2">
                  {run.objective ?? t("untitledRun")}
                </bdi>
                <span className="text-app-ink-subtle mt-0.5 flex flex-wrap items-center gap-x-3">
                  <TaskStatus status={run.status} />
                  <RelativeDate value={run.created_at} />
                </span>
                {run.error_message ? (
                  <span className="text-app-danger block truncate">
                    {run.error_message}
                  </span>
                ) : null}
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
