"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useFormatter, useTranslations } from "next-intl";

import {
  Field,
  INPUT,
  MutationError,
  SECONDARY_BUTTON,
} from "@/components/protect/ui";
import { addAiIssueNote, updateAiIssue } from "@/lib/api/ai-security";
import { protectKeys } from "@/lib/api/protect-keys";
import { listTeamMembers } from "@/lib/api/team";
import {
  ISSUE_STATUSES,
  SEVERITIES,
  type AiIssueDetail,
  type IssueStatus,
  type Severity,
} from "@/lib/schemas/ai-security";
import { useAuthSession } from "@/lib/use-auth-session";

/** Status, severity, assignee, and notes. Readers see the values and notes only. */
export function IssueTriage({
  issue,
  canManage,
}: {
  issue: AiIssueDetail;
  canManage: boolean;
}) {
  const t = useTranslations("protect");
  const format = useFormatter();
  const queryClient = useQueryClient();
  const { state } = useAuthSession();
  const [note, setNote] = useState("");
  const [reason, setReason] = useState(issue.resolution_note ?? "");
  const detailKey = protectKeys.issue(issue.id);

  const update = useMutation({
    mutationFn: (changes: Parameters<typeof updateAiIssue>[1]) =>
      updateAiIssue(issue.id, changes),
    onSuccess: (saved) => {
      queryClient.setQueryData(detailKey, saved);
      return queryClient.invalidateQueries({
        queryKey: protectKeys.issueLists,
      });
    },
  });
  const addNote = useMutation({
    mutationFn: (body: string) => addAiIssueNote(issue.id, body),
    onSuccess: () => {
      setNote("");
      return queryClient.invalidateQueries({ queryKey: detailKey });
    },
  });
  const members = useQuery({
    queryKey: protectKeys.members,
    queryFn: () => listTeamMembers({ limit: 100, status: "active" }),
    enabled: canManage,
    retry: false,
  });

  // The own account and the current assignee are there even without the list.
  const people = new Map<string, string>();
  const me = state.session;
  if (me?.userId) people.set(me.userId, t("issues.assignToMe"));
  for (const member of members.data?.items ?? []) {
    if (member.user_id && member.user_id !== me?.userId) {
      people.set(member.user_id, member.name || member.email);
    }
  }
  if (issue.assignee && !people.has(issue.assignee.user_id)) {
    people.set(
      issue.assignee.user_id,
      issue.assignee.display_name ?? t("common.unknown"),
    );
  }
  const closed =
    issue.status === "resolved" || issue.status === "false_positive";

  return (
    <section className="bg-app-subtle space-y-4 rounded-xl p-4">
      <h3 className="font-bold">{t("issues.triage")}</h3>
      {canManage ? (
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label={t("issues.status")}>
            {(control) => (
              <select
                {...control}
                className={INPUT}
                value={issue.status}
                disabled={update.isPending}
                onChange={(event) =>
                  update.mutate({ status: event.target.value as IssueStatus })
                }
              >
                {ISSUE_STATUSES.map((key) => (
                  <option key={key} value={key}>
                    {t(`status.${key}`)}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label={t("issues.severity")}>
            {(control) => (
              <select
                {...control}
                className={INPUT}
                value={issue.severity}
                disabled={update.isPending}
                onChange={(event) =>
                  update.mutate({ severity: event.target.value as Severity })
                }
              >
                {SEVERITIES.map((key) => (
                  <option key={key} value={key}>
                    {t(`severity.${key}`)}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label={t("issues.assignee")}>
            {(control) => (
              <select
                {...control}
                className={INPUT}
                value={issue.assignee?.user_id ?? ""}
                disabled={update.isPending}
                onChange={(event) =>
                  update.mutate({
                    assignee_user_id: event.target.value || null,
                  })
                }
              >
                <option value="">{t("issues.unassigned")}</option>
                {[...people].map(([userId, name]) => (
                  <option key={userId} value={userId}>
                    {name}
                  </option>
                ))}
              </select>
            )}
          </Field>
        </div>
      ) : (
        <p className="text-sm">
          {t("issues.assignee")}:{" "}
          {issue.assignee?.display_name ?? t("issues.unassigned")}
        </p>
      )}
      {canManage && closed ? (
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            update.mutate({ resolution_note: reason.trim() });
          }}
        >
          <Field label={t("issues.resolutionNote")}>
            {(control) => (
              <textarea
                {...control}
                className={INPUT}
                rows={2}
                maxLength={2000}
                value={reason}
                onChange={(event) => setReason(event.target.value)}
              />
            )}
          </Field>
          <button
            type="submit"
            disabled={
              update.isPending ||
              reason.trim() === (issue.resolution_note ?? "")
            }
            className={SECONDARY_BUTTON}
          >
            {t("issues.saveResolution")}
          </button>
        </form>
      ) : issue.resolution_note ? (
        <p className="text-sm break-words">
          {t("issues.resolutionNote")}: {issue.resolution_note}
        </p>
      ) : null}
      <MutationError error={update.error} />

      <h4 className="text-sm font-bold">{t("issues.notes")}</h4>
      {issue.notes.length === 0 ? (
        <p className="text-app-ink-muted text-sm">{t("issues.noNotes")}</p>
      ) : (
        <ul className="space-y-2">
          {issue.notes.map((item) => (
            <li key={item.id} className="bg-app-surface rounded-lg p-3 text-sm">
              <p className="text-app-ink-muted text-xs">
                {item.author?.display_name ?? t("common.unknown")},{" "}
                {format.dateTime(new Date(item.created_at), {
                  dateStyle: "medium",
                  timeStyle: "short",
                })}
              </p>
              <p className="break-words whitespace-pre-wrap">{item.body}</p>
            </li>
          ))}
        </ul>
      )}
      {canManage ? (
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            addNote.mutate(note.trim());
          }}
        >
          <Field label={t("issues.newNote")}>
            {(control) => (
              <textarea
                {...control}
                className={INPUT}
                rows={3}
                maxLength={4000}
                value={note}
                onChange={(event) => setNote(event.target.value)}
              />
            )}
          </Field>
          <button
            type="submit"
            disabled={addNote.isPending || !note.trim()}
            className={SECONDARY_BUTTON}
          >
            {t("issues.addNote")}
          </button>
          <MutationError error={addNote.error} />
        </form>
      ) : null}
    </section>
  );
}
