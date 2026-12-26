"use client";

import { useId, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { StatusText } from "@/components/documents/StatusText";
import {
  objectEntries,
  taskStatusTone,
} from "@/components/workspace/tasks/task-format";

/** State of a task, step, tool call or approval, in words. */
export function TaskStatus({ status }: { status: string }) {
  const t = useTranslations("agentWorkspace.statuses");
  return <StatusText tone={taskStatusTone(status)} label={t(status)} />;
}

/** A row that opens to show its details. */
export function DetailRow({
  summary,
  children,
}: {
  summary: ReactNode;
  /** Leave out when there is nothing to open. */
  children?: ReactNode;
}) {
  const [isOpen, setIsOpen] = useState(false);
  const panelId = useId();
  if (!children) return <div className="py-2.5 text-sm">{summary}</div>;
  return (
    <div className="text-sm">
      <button
        type="button"
        aria-expanded={isOpen}
        aria-controls={isOpen ? panelId : undefined}
        onClick={() => setIsOpen((open) => !open)}
        className="app-focus flex w-full items-start justify-between gap-3 rounded py-2.5 text-start"
      >
        <span className="min-w-0 flex-1">{summary}</span>
        <ChevronDown
          aria-hidden="true"
          className={clsx(
            "text-app-ink-subtle mt-0.5 h-4 w-4 shrink-0 transition-transform",
            isOpen && "rotate-180",
          )}
        />
      </button>
      {isOpen ? (
        <div id={panelId} className="space-y-3 pb-4">
          {children}
        </div>
      ) : null}
    </div>
  );
}

/** Rows with a line between them. */
export function RowList({ children }: { children: ReactNode }) {
  return (
    <ul className="divide-app-border border-app-border divide-y border-y">
      {children}
    </ul>
  );
}

/** Technical fields as "name: value", always left to right. */
export function FieldList({
  title,
  data,
}: {
  title?: string;
  data: Record<string, unknown> | null | undefined;
}) {
  const entries = objectEntries(data);
  if (entries.length === 0) return null;
  return (
    <div>
      {title ? <p className="text-app-ink-subtle mb-1">{title}</p> : null}
      <dl dir="ltr" className="space-y-0.5 text-start font-mono text-xs">
        {entries.map(([name, value]) => (
          <div key={name} className="flex gap-2">
            <dt className="text-app-ink-subtle shrink-0">{name}:</dt>
            <dd className="text-app-ink min-w-0 break-all">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
