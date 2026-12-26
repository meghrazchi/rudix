"use client";

import { useMemo } from "react";

import { AdminTable } from "@/components/admin/kit/AdminTable";
import { When } from "@/components/admin/kit/When";
import { roleKey } from "@/components/admin/team/teamShared";
import type { TeamController } from "@/components/admin/team/useTeamController";
import type { TableColumn } from "@/components/ui/table/types";
import type { OrganizationInvitation } from "@/lib/api/team-invitations";

const invitationId = (invitation: OrganizationInvitation) =>
  invitation.invitation_id;
const invitationEmail = (invitation: OrganizationInvitation) =>
  invitation.email;

export function InvitationsSection({ ctl }: { ctl: TeamController }) {
  const { t, invitationsQuery, resendMutation, revokeMutation } = ctl;
  const columns = useMemo<TableColumn<OrganizationInvitation>[]>(
    () => [
      {
        id: "email",
        header: t("columns.email"),
        cell: (invitation) => (
          <span className="font-medium break-all">{invitation.email}</span>
        ),
      },
      {
        id: "role",
        header: t("columns.role"),
        cell: (invitation) => t(roleKey(invitation.role)),
      },
      {
        id: "invitedBy",
        header: t("columns.invitedBy"),
        cell: (invitation) => invitation.invited_by_name ?? "-",
      },
      {
        id: "expires",
        header: t("columns.expires"),
        cell: (invitation) => <When value={invitation.expires_at} />,
      },
      {
        id: "sent",
        header: t("columns.sent"),
        cell: (invitation) =>
          t("timesSent", { count: invitation.resend_count + 1 }),
      },
    ],
    [t],
  );
  return (
    <AdminTable
      label={t("pendingInvitations")}
      columns={columns}
      rows={ctl.invitations}
      rowId={invitationId}
      rowLabel={invitationEmail}
      rowActions={(invitation) => [
        {
          label: t("actions.resend"),
          disabled: resendMutation.isPending,
          onSelect: () => resendMutation.mutate(invitation.invitation_id),
        },
        {
          label: t("actions.revoke"),
          danger: true,
          disabled: revokeMutation.isPending,
          onSelect: () => ctl.setConfirmAction({ kind: "revoke", invitation }),
        },
      ]}
      isLoading={invitationsQuery.isLoading}
      error={invitationsQuery.error}
      onRetry={() => void invitationsQuery.refetch()}
      emptyTitle={t("empty.invitations")}
      emptyDescription={t("empty.invitationsHint")}
    />
  );
}
