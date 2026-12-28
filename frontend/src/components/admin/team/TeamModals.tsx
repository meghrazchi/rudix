"use client";

import dynamic from "next/dynamic";
import { ChangeRoleDialog } from "@/components/admin/team/ChangeRoleDialog";
import { ResetMfaDialog } from "@/components/admin/team/ResetMfaDialog";
import type { ConfirmAction } from "@/components/admin/team/teamShared";
import type { TeamController } from "@/components/admin/team/useTeamController";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { queryKeys } from "@/lib/api/query";

// The dialogs with a form bring the form library; it loads with them.
const InviteDialog = dynamic(
  () =>
    import("@/components/admin/team/InviteDialog").then(
      (module) => module.InviteDialog,
    ),
  { ssr: false },
);

const SetPasswordDialog = dynamic(
  () =>
    import("@/components/admin/team/SetPasswordDialog").then(
      (module) => module.SetPasswordDialog,
    ),
  { ssr: false },
);

/** Title, text and button of a confirmation. */
function confirmText(t: TeamController["t"], action: ConfirmAction) {
  if (action.kind === "revoke") {
    return {
      title: t("confirmRevoke.title", { email: action.invitation.email }),
      description: t("confirmRevoke.description"),
      confirmLabel: t("actions.revoke"),
    };
  }
  const name = action.member.name || action.member.email;
  return action.kind === "remove"
    ? {
        title: t("confirmRemove.title", { name }),
        description: t("confirmRemove.description"),
        confirmLabel: t("actions.remove"),
        // Removal cannot be undone.
        typeToConfirm: action.member.email,
      }
    : action.kind === "reactivate"
      ? {
          title: t("confirmReactivate.title", { name }),
          description: t("confirmReactivate.description"),
          confirmLabel: t("actions.reactivate"),
          destructive: false,
        }
      : {
          title: t("confirmDeactivate.title", { name }),
          description: t("confirmDeactivate.description"),
          confirmLabel: t("actions.deactivate"),
        };
}

export function TeamModals({ ctl }: { ctl: TeamController }) {
  const {
    t,
    queryClient,
    confirmAction,
    roleMember,
    setPasswordMember,
    resetMfaMember,
    updateRoleMutation,
    resetMfaMutation,
  } = ctl;

  return (
    <>
      {ctl.showInviteDialog ? (
        <InviteDialog
          onClose={() => ctl.setShowInviteDialog(false)}
          onSuccess={() => {
            ctl.setShowInviteDialog(false);
            ctl.setToast({ tone: "success", message: t("toasts.inviteSent") });
            void queryClient.invalidateQueries({
              queryKey: queryKeys.adminTeam.all,
            });
          }}
        />
      ) : null}

      {confirmAction ? (
        <ConfirmDialog
          open
          {...confirmText(t, confirmAction)}
          onConfirm={ctl.handleConfirm}
          onClose={() => ctl.setConfirmAction(null)}
          pending={
            ctl.removeMutation.isPending ||
            ctl.deactivateMutation.isPending ||
            ctl.reactivateMutation.isPending ||
            ctl.revokeMutation.isPending
          }
        />
      ) : null}

      {roleMember ? (
        <ChangeRoleDialog
          member={roleMember}
          isPending={updateRoleMutation.isPending}
          error={ctl.roleError}
          onClose={() => ctl.setRoleMember(null)}
          onSave={(role) =>
            updateRoleMutation.mutate({ memberId: roleMember.member_id, role })
          }
        />
      ) : null}

      {resetMfaMember ? (
        <ResetMfaDialog
          member={resetMfaMember}
          isPending={resetMfaMutation.isPending}
          error={ctl.resetMfaError}
          onCancel={() => ctl.setResetMfaMember(null)}
          onConfirm={(reason) =>
            resetMfaMutation.mutate({
              memberId: resetMfaMember.member_id,
              reason,
            })
          }
        />
      ) : null}

      {setPasswordMember ? (
        <SetPasswordDialog
          member={setPasswordMember}
          onClose={() => ctl.setSetPasswordMember(null)}
          onSuccess={() => {
            ctl.setSetPasswordMember(null);
            ctl.setToast({
              tone: "success",
              message: t("toasts.passwordUpdated"),
            });
          }}
        />
      ) : null}
    </>
  );
}
