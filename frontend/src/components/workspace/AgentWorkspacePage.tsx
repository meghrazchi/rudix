"use client";

import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Plus } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { PageContainer } from "@/components/templates/PageContainer";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { SectionState } from "@/components/ui/SectionState";
import { AgentApprovalQueuePanel } from "@/components/workspace/AgentApprovalQueuePanel";
import { NewTaskForm } from "@/components/workspace/tasks/NewTaskForm";
import { POLL_INTERVAL_MS } from "@/components/workspace/tasks/task-format";
import { TaskDetail } from "@/components/workspace/tasks/TaskDetail";
import { TaskList } from "@/components/workspace/tasks/TaskList";
import { listAgentRuns } from "@/lib/api/agent";
import { queryKeys } from "@/lib/api/query";
import { useRealtimeAwareInterval } from "@/lib/realtime/polling";

const RUN_LIST_LIMIT = 20;

/** `null`: nothing chosen yet, so the latest task is shown. */
type View = { kind: "new" } | { kind: "task"; runId: string } | null;

/** Agent tasks: approvals first, then the tasks next to the open one. */
export function AgentWorkspacePage() {
  const t = useTranslations("agentWorkspace");
  const tNav = useTranslations("nav.items.agentTasks");
  const [view, setView] = useState<View>(null);
  const mainRef = useRef<HTMLDivElement>(null);

  const interval = useRealtimeAwareInterval(POLL_INTERVAL_MS);
  const query = useQuery({
    queryKey: queryKeys.agent.runs({ limit: RUN_LIST_LIMIT }),
    queryFn: () => listAgentRuns({ limit: RUN_LIST_LIMIT }),
    refetchInterval: interval,
    refetchIntervalInBackground: false,
  });
  const runs = query.data?.runs ?? [];
  const runId =
    view?.kind === "task"
      ? view.runId
      : view === null
        ? (runs[0]?.run_id ?? null)
        : null;
  const hasTasks = runs.length > 0;

  function show(next: View) {
    setView(next);
    mainRef.current?.scrollIntoView?.({ block: "start" });
  }

  return (
    <PageContainer>
      <PageHeader
        title={tNav("label")}
        description={tNav("description")}
        actions={
          (hasTasks || query.isError) && view?.kind !== "new" ? (
            <Button
              variant="primary"
              icon={<Plus aria-hidden="true" className="h-4 w-4" />}
              onClick={() => show({ kind: "new" })}
            >
              {t("newRun")}
            </Button>
          ) : null
        }
      />
      <AgentApprovalQueuePanel />
      <SectionState
        isLoading={query.isLoading}
        // An open task stays usable when a later refresh of the list fails.
        error={query.data || view ? null : query.error}
        onRetry={() => void query.refetch()}
      >
        <div
          ref={mainRef}
          className={clsx(
            "scroll-mt-4",
            hasTasks && "grid gap-8 lg:grid-cols-[17rem_minmax(0,1fr)]",
          )}
        >
          {hasTasks ? (
            <div className={clsx("-mx-3", view && "hidden lg:block")}>
              <TaskList
                runs={runs}
                total={query.data!.total}
                selectedRunId={runId}
                onSelect={(id) => show({ kind: "task", runId: id })}
              />
            </div>
          ) : null}
          {/* A phone shows the list first, then what was chosen from it. */}
          <div
            className={clsx("min-w-0", hasTasks && !view && "hidden lg:block")}
          >
            {hasTasks && view ? (
              <Button
                size="sm"
                variant="ghost"
                className="-ms-3 mb-3 lg:hidden!"
                icon={
                  <ArrowLeft
                    aria-hidden="true"
                    className="rtl-mirror h-4 w-4"
                  />
                }
                onClick={() => show(null)}
              >
                {t("backToTasks")}
              </Button>
            ) : null}
            {runId ? (
              <TaskDetail key={runId} runId={runId} />
            ) : (
              <NewTaskForm
                onCreated={(id) => show({ kind: "task", runId: id })}
              />
            )}
          </div>
        </div>
      </SectionState>
    </PageContainer>
  );
}
