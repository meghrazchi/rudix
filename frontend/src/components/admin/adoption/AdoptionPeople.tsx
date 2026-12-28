"use client";

import { useState } from "react";
import { MoreHorizontal } from "lucide-react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import type { DateWindow } from "@/components/admin/insights/period";
import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { useFigures } from "@/components/admin/insights/use-figures";
import { useRoleLabel } from "@/components/admin/insights/use-role-label";
import { Button } from "@/components/ui/Button";
import { Popover } from "@/components/ui/Popover";
import { DataTable } from "@/components/ui/table/DataTable";
import type { TableColumn } from "@/components/ui/table/types";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  listUsageAdoptionUsers,
  sendOnboardingReminder,
} from "@/lib/api/usage-adoption";
import type { UsageAdoptionUserRow } from "@/lib/schemas/usage-adoption";

const PAGE_SIZE = 25;

/** Everybody in the organization with what they did in the period. */
export function AdoptionPeople({
  window,
  role,
}: {
  window: DateWindow;
  role: string | null;
}) {
  const t = useTranslations("adminUsageAdoption");
  const figures = useFigures();
  const roleLabel = useRoleLabel();
  const scope = `${window.from}:${window.to}:${role}`;
  const [paging, setPaging] = useState({ scope, page: 1 });
  // Another period or role starts on the first page again.
  const page = paging.scope === scope ? paging.page : 1;
  const query = {
    ...window,
    ...(role ? { role } : {}),
    page,
    page_size: PAGE_SIZE,
  };
  const users = useQuery({
    queryKey: queryKeys.admin.usageAdoptionUsers(query),
    queryFn: () => listUsageAdoptionUsers(query),
  });
  const [reminded, setReminded] = useState<readonly string[]>([]);
  const reminder = useMutation({
    mutationFn: (row: UsageAdoptionUserRow) =>
      sendOnboardingReminder(row.user_id),
    onSuccess: (_, row) => setReminded((ids) => [...ids, row.user_id]),
  });

  const count = (
    id: keyof UsageAdoptionUserRow & string,
    header: string,
    pick: (row: UsageAdoptionUserRow) => number,
    defaultHidden = false,
  ): TableColumn<UsageAdoptionUserRow> => ({
    id,
    header,
    align: "end",
    defaultHidden,
    cell: (row) => figures.number(pick(row)),
  });
  const columns: TableColumn<UsageAdoptionUserRow>[] = [
    {
      id: "name",
      header: t("table.user"),
      cell: (row) => (
        <span dir="auto">
          {row.name}
          <span className="text-app-ink-subtle block font-normal">
            {row.email}
          </span>
        </span>
      ),
    },
    {
      id: "role",
      header: t("table.role"),
      cell: (row) => roleLabel(row.role),
    },
    {
      id: "active",
      header: t("table.lastActive"),
      cell: (row) => <RelativeDate value={row.last_active_at} />,
    },
    count(
      "questions_asked",
      t("table.questionsAsked"),
      (r) => r.questions_asked,
    ),
    count("sources_used", t("table.sourcesUsed"), (r) => r.sources_used, true),
    count(
      "citation_clicks",
      t("table.citationClicks"),
      (r) => r.citation_clicks,
      true,
    ),
    count(
      "feedback_submitted",
      t("table.feedback"),
      (r) => r.feedback_submitted,
      true,
    ),
    count(
      "saved_answers",
      t("table.savedAnswers"),
      (r) => r.saved_answers,
      true,
    ),
    {
      id: "onboarding",
      header: t("table.onboarding"),
      cell: (row) =>
        reminded.includes(row.user_id)
          ? t("actions.reminderSent")
          : t(`onboardingStatus.${row.onboarding_status}`),
    },
    {
      id: "actions",
      header: t("table.actions"),
      align: "end",
      cell: (row) => (
        <Popover
          floating
          size="sm"
          label={t("actions.menu", { name: row.name })}
          icon={<MoreHorizontal aria-hidden="true" className="h-4 w-4" />}
        >
          {(close) => (
            <div className="flex flex-col p-1.5">
              {row.onboarding_status !== "completed" &&
              !reminded.includes(row.user_id) ? (
                <Button
                  variant="ghost"
                  size="sm"
                  className="justify-start"
                  onClick={() => {
                    reminder.mutate(row);
                    close();
                  }}
                >
                  {t("actions.sendReminder")}
                </Button>
              ) : null}
              <Button
                variant="ghost"
                size="sm"
                className="justify-start"
                href="/admin/security/audit-log"
              >
                {t("actions.viewActivity")}
              </Button>
            </div>
          )}
        </Popover>
      ),
    },
  ];

  return (
    <>
      {reminder.isError ? (
        <p role="alert" className="text-app-danger mb-3 text-sm">
          {t("actions.reminderFailed", {
            name: reminder.variables.name,
            reason: getApiErrorMessage(reminder.error),
          })}
        </p>
      ) : null}
      <DataTable
        label={t("tabs.people")}
        storageKey="adoption-people"
        columns={columns}
        rows={users.data?.rows ?? []}
        rowId={(row) => row.user_id}
        isLoading={users.isPending}
        error={users.error}
        onRetry={() => void users.refetch()}
        emptyTitle={t("states.empty")}
        paging={{
          kind: "pages",
          page,
          pageSize: PAGE_SIZE,
          total: users.data?.total ?? 0,
          onPageChange: (next) => setPaging({ scope, page: next }),
        }}
      />
    </>
  );
}
