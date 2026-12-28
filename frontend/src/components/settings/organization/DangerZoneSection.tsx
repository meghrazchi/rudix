"use client";

import { useState, type ReactNode } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { PersonPicker } from "@/components/admin/access/PersonPicker";
import type { PickerOption } from "@/components/admin/kit/SearchPicker";
import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  archiveOrganization,
  deleteOrganization,
  exportOrganizationData,
  transferOwnership,
  type OrganizationCapabilities,
} from "@/lib/api/organization";

type Task = "export" | "transfer" | "archive" | "delete";

/** What only an owner can do with the whole organization. */
export function DangerZoneSection({
  capabilities,
  session,
}: {
  capabilities: OrganizationCapabilities;
  session: { organizationName?: string | null } | null;
}) {
  const t = useTranslations("adminDangerZone");
  const [asking, setAsking] = useState<Task | null>(null);
  const [newOwner, setNewOwner] = useState<PickerOption | null>(null);
  const tasks = (
    [
      ["export", capabilities.exportEnabled],
      ["transfer", capabilities.transferOwnershipEnabled],
      ["archive", capabilities.archiveEnabled],
      ["delete", capabilities.deleteEnabled],
    ] as const
  )
    .filter(([, enabled]) => enabled)
    .map(([task]) => task);

  const taskMutation = useMutation<string | null, Error, Task>({
    mutationFn: async (task) => {
      if (task === "export") {
        return (await exportOrganizationData()).download_url ?? null;
      }
      // The button is only enabled with a chosen person.
      if (task === "transfer") await transferOwnership(newOwner!.id);
      else if (task === "archive") await archiveOrganization();
      else await deleteOrganization();
      return null;
    },
    onSuccess: () => {
      setAsking(null);
      setNewOwner(null);
    },
  });
  const ask = (task: Task) => {
    taskMutation.reset();
    setAsking(task);
  };
  // Without a known name the word for "organization" has to be typed.
  const typedName = session?.organizationName?.trim() || t("fallbackName");
  const done = taskMutation.isSuccess ? taskMutation.variables : null;

  return (
    <Section title={t("title")} description={t("description")}>
      {tasks.length === 0 ? (
        <p className="text-app-ink-muted text-sm">{t("notOffered")}</p>
      ) : (
        <ul className="border-app-border border-t">
          {tasks.map((task) => (
            <TaskRow
              key={task}
              title={t(`${task}.title`)}
              description={t(`${task}.description`)}
              action={
                <Button
                  variant={task === "delete" ? "danger" : "secondary"}
                  disabled={task === "transfer" && !newOwner}
                  onClick={() => ask(task)}
                >
                  {t(`${task}.action`)}
                </Button>
              }
            >
              {task === "transfer" ? (
                <PersonPicker
                  required
                  value={newOwner}
                  onSelect={setNewOwner}
                />
              ) : null}
            </TaskRow>
          ))}
        </ul>
      )}
      {done ? (
        <div className="mt-4">
          <Notice
            tone="success"
            action={
              taskMutation.data ? (
                <a
                  href={taskMutation.data}
                  className="app-focus text-app-accent rounded font-medium hover:underline"
                >
                  {t("export.download")}
                </a>
              ) : undefined
            }
          >
            {t(
              done === "export" && taskMutation.data
                ? "export.ready"
                : `${done}.done`,
            )}
          </Notice>
        </div>
      ) : null}
      {asking ? (
        <ConfirmDialog
          open
          title={t(`${asking}.confirmTitle`, {
            name: typedName,
            person: newOwner?.detail ?? "",
          })}
          description={t(`${asking}.confirmText`)}
          confirmLabel={t(`${asking}.action`)}
          destructive={asking !== "export"}
          typeToConfirm={
            asking === "transfer" || asking === "delete" ? typedName : undefined
          }
          pending={taskMutation.isPending}
          error={
            taskMutation.isError ? getApiErrorMessage(taskMutation.error) : null
          }
          onConfirm={() => taskMutation.mutate(asking)}
          onClose={() => setAsking(null)}
        />
      ) : null}
    </Section>
  );
}

function TaskRow({
  title,
  description,
  action,
  children,
}: {
  title: string;
  description: string;
  action: ReactNode;
  children?: ReactNode;
}) {
  return (
    <li className="border-app-border flex flex-col items-start justify-between gap-x-8 gap-y-3 border-b py-4 text-sm sm:flex-row">
      <div className="w-full max-w-xl min-w-0">
        <h3 className="text-app-ink font-medium">{title}</h3>
        <p className="text-app-ink-muted mt-0.5">{description}</p>
        {children ? <div className="mt-3 max-w-sm">{children}</div> : null}
      </div>
      <div className="shrink-0">{action}</div>
    </li>
  );
}
