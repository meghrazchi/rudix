"use client";

import { useMemo } from "react";
import { useTranslations } from "next-intl";

import { AdminTable } from "@/components/admin/kit/AdminTable";
import type { MenuAction } from "@/components/admin/kit/RowMenu";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import {
  INVITE_ROLES,
  PAGE_SIZE,
  roleKey,
} from "@/components/admin/team/teamShared";
import type { TeamController } from "@/components/admin/team/useTeamController";
import type { TableColumn } from "@/components/ui/table/types";
import type { TeamMember } from "@/lib/api/team";

const memberId = (member: TeamMember) => member.member_id;
const memberName = (member: TeamMember) => member.name || member.email;

export function MembersSection({ ctl }: { ctl: TeamController }) {
  const { t, membersQuery, capabilities, isMutating } = ctl;
  const tMfa = useTranslations("authMfa");
  const columns = useMemo<TableColumn<TeamMember>[]>(
    () => [
      {
        id: "name",
        header: t("columns.name"),
        cell: (member) => (
          <>
            <span className="block font-medium">{memberName(member)}</span>
            {member.name ? (
              <span className="text-app-ink-subtle block text-[13px] font-normal break-all">
                {member.email}
              </span>
            ) : null}
          </>
        ),
      },
      {
        id: "role",
        header: t("columns.role"),
        cell: (member) => t(roleKey(member.role)),
      },
      {
        id: "status",
        header: t("columns.status"),
        cell: (member) => (
          <StateText
            label={t(`statuses.${member.status}`)}
            tone={
              member.status === "active" || member.status === "invited"
                ? "neutral"
                : "warning"
            }
          />
        ),
      },
      {
        id: "joined",
        header: t("columns.joined"),
        cell: (member) => <When value={member.created_at} />,
      },
    ],
    [t],
  );

  function rowActions(member: TeamMember): MenuAction[] {
    const isOwnerRow = member.role === "owner";
    const isDisabled = member.status === "disabled";
    // The server refuses these for everybody but owners.
    const outOfReach = isOwnerRow && !ctl.isOwner;
    const canResetMfa = ctl.isOwner && member.user_id !== ctl.userId;
    return [
      ...(isOwnerRow
        ? []
        : [
            {
              label: t("changeRole.action"),
              disabled: isMutating || !capabilities.updateRoleEnabled,
              onSelect: () => ctl.setRoleMember(member),
            },
          ]),
      ...(outOfReach
        ? []
        : [
            {
              label: t("password.title"),
              disabled: isMutating,
              onSelect: () => ctl.setSetPasswordMember(member),
            },
          ]),
      ...(canResetMfa
        ? [
            {
              label: tMfa("reset.action"),
              disabled: isMutating,
              onSelect: () => ctl.openResetMfa(member),
            },
          ]
        : []),
      ...(isDisabled && !outOfReach
        ? [
            {
              label: t("actions.reactivate"),
              disabled: isMutating,
              onSelect: () =>
                ctl.setConfirmAction({ kind: "reactivate", member }),
            },
          ]
        : []),
      ...(isOwnerRow || isDisabled
        ? []
        : [
            {
              label: t("actions.deactivate"),
              danger: true,
              disabled: isMutating,
              onSelect: () =>
                ctl.setConfirmAction({ kind: "deactivate", member }),
            },
          ]),
      ...(isOwnerRow
        ? []
        : [
            {
              label: t("actions.remove"),
              danger: true,
              disabled: isMutating || !capabilities.removeMemberEnabled,
              onSelect: () => ctl.setConfirmAction({ kind: "remove", member }),
            },
          ]),
    ];
  }

  return (
    <AdminTable
      label={t("members")}
      columns={columns}
      rows={ctl.members}
      rowId={memberId}
      rowLabel={memberName}
      rowActions={rowActions}
      isLoading={membersQuery.isLoading}
      error={membersQuery.error}
      onRetry={() => void membersQuery.refetch()}
      emptyTitle={
        capabilities.listMembersEnabled
          ? t("empty.members")
          : t("empty.membersUnavailable")
      }
      search={{
        value: ctl.searchInput,
        onChange: ctl.changeSearch,
        placeholder: t("searchPlaceholder"),
      }}
      filters={[
        {
          id: "role",
          label: t("columns.role"),
          value: ctl.roleFilter || null,
          onChange: ctl.changeRoleFilter,
          options: ["owner", ...INVITE_ROLES].map((role) => ({
            value: role,
            label: t(roleKey(role)),
          })),
        },
        {
          id: "status",
          label: t("columns.status"),
          value: ctl.statusFilter || null,
          onChange: ctl.changeStatusFilter,
          options: ["active", "invited", "disabled"].map((status) => ({
            value: status,
            label: t(`statuses.${status}`),
          })),
        },
      ]}
      paging={
        ctl.membersTotal > PAGE_SIZE
          ? {
              kind: "pages",
              page: ctl.page,
              pageSize: PAGE_SIZE,
              total: ctl.membersTotal,
              onPageChange: ctl.setPage,
            }
          : undefined
      }
    />
  );
}
