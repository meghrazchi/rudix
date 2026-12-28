import { useEffect, useMemo, useState } from "react";
import { resetTeamMemberMfa } from "@/lib/api/mfa";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import { useAuthSession } from "@/lib/use-auth-session";
import {
  getTeamCapabilities,
  listTeamMembers,
  removeTeamMember,
  updateTeamMemberRole,
  type TeamMember,
  type TeamInviteRole,
} from "@/lib/api/team";
import {
  listInvitations,
  resendInvitation,
  revokeInvitation,
  deactivateTeamMember,
  reactivateTeamMember,
} from "@/lib/api/team-invitations";
import {
  PAGE_SIZE,
  teamErrorText,
  type ConfirmAction,
} from "@/components/admin/team/teamShared";
import { useUrlPage, useUrlState } from "@/components/ui/use-url-state";
import { INVITE_ROLES } from "@/components/admin/team/teamShared";
import { queryKeys } from "@/lib/api/query";
import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";

export function useTeamController() {
  const t = useTranslations("adminTeam");
  const tMfa = useTranslations("authMfa");
  const { state } = useAuthSession();
  const queryClient = useQueryClient();
  // 0.9.0 (R09-02): actions on a member's access may need a step-up.
  const { runWithStepUp } = useStepUp();
  const [resetMfaMember, setResetMfaMember] = useState<TeamMember | null>(null);
  const [resetMfaError, setResetMfaError] = useState<string | null>(null);

  const [searchInput, setSearchInput] = useUrlState("q", "");
  const searchQuery = useDebouncedValue(searchInput.trim());
  const [roleFilter, setRoleFilter] = useUrlState<string>("role", "", [
    "owner",
    ...INVITE_ROLES,
  ]);
  const [statusFilter, setStatusFilter] = useUrlState<string>("status", "", [
    "active",
    "invited",
    "disabled",
  ]);
  const [page, setPage] = useUrlPage();
  const [showInviteDialog, setShowInviteDialog] = useState(false);
  const [confirmAction, setConfirmAction] = useState<ConfirmAction | null>(
    null,
  );
  const [setPasswordMember, setSetPasswordMember] = useState<TeamMember | null>(
    null,
  );
  const [roleMember, setRoleMemberState] = useState<TeamMember | null>(null);
  const [roleError, setRoleError] = useState<string | null>(null);
  const [toast, setToast] = useState<{
    tone: "success" | "error";
    message: string;
  } | null>(null);

  const capabilities = useMemo(() => getTeamCapabilities(), []);

  const role = state.session?.role;
  const isAdmin = role === "owner" || role === "admin";
  // Only owners may reset another member's MFA (the action stays hidden).
  const isOwner = role === "owner";

  useEffect(() => {
    // An error stays until it is dismissed.
    if (toast?.tone !== "success") return;
    const t = setTimeout(() => setToast(null), 4000);
    return () => clearTimeout(t);
  }, [toast]);

  const offset = (page - 1) * PAGE_SIZE;

  const membersQuery = useQuery({
    queryKey: queryKeys.adminTeam.members(
      PAGE_SIZE,
      offset,
      searchQuery,
      roleFilter,
      statusFilter,
    ),
    queryFn: () =>
      listTeamMembers({
        limit: PAGE_SIZE,
        offset,
        search: searchQuery || undefined,
        ...(roleFilter ? { role: roleFilter } : {}),
        ...(statusFilter ? { status: statusFilter } : {}),
      } as Parameters<typeof listTeamMembers>[0]),
    enabled: isAdmin && capabilities.listMembersEnabled,
    retry: false,
  });

  const invitationsQuery = useQuery({
    queryKey: queryKeys.adminTeam.invitations,
    queryFn: () => listInvitations({ limit: 100, offset: 0 }),
    enabled: isAdmin,
    retry: false,
  });

  const updateRoleMutation = useMutation({
    mutationFn: ({
      memberId,
      role,
    }: {
      memberId: string;
      role: TeamInviteRole;
    }) => runWithStepUp(() => updateTeamMemberRole(memberId, { role })),
    onSuccess: async () => {
      setRoleMemberState(null);
      setToast({ tone: "success", message: t("toasts.roleUpdated") });
      await queryClient.invalidateQueries({
        queryKey: queryKeys.adminTeam.membersAll,
      });
    },
    onError: (err) => {
      if (isStepUpCancelledError(err)) return;
      setRoleError(teamErrorText(t, err));
    },
  });

  const resetMfaMutation = useMutation({
    mutationFn: ({ memberId, reason }: { memberId: string; reason: string }) =>
      runWithStepUp(() => resetTeamMemberMfa(memberId, reason)),
    onSuccess: () => {
      setResetMfaMember(null);
      setResetMfaError(null);
      setToast({ tone: "success", message: tMfa("reset.done") });
    },
    onError: (err) => {
      if (isStepUpCancelledError(err)) return;
      setResetMfaError(tMfa("reset.failed"));
    },
  });

  const removeMutation = useMutation({
    mutationFn: (memberId: string) =>
      runWithStepUp(() => removeTeamMember(memberId)),
    onSuccess: async () => {
      setToast({ tone: "success", message: t("toasts.memberRemoved") });
      setConfirmAction(null);
      await queryClient.invalidateQueries({
        queryKey: queryKeys.adminTeam.all,
      });
    },
    onError: (err) => {
      setConfirmAction(null);
      if (isStepUpCancelledError(err)) return;
      setToast({ tone: "error", message: teamErrorText(t, err) });
    },
  });

  const deactivateMutation = useMutation({
    mutationFn: (memberId: string) =>
      runWithStepUp(() => deactivateTeamMember(memberId)),
    onSuccess: async () => {
      setToast({ tone: "success", message: t("toasts.memberDeactivated") });
      setConfirmAction(null);
      await queryClient.invalidateQueries({
        queryKey: queryKeys.adminTeam.all,
      });
    },
    onError: (err) => {
      setConfirmAction(null);
      if (isStepUpCancelledError(err)) return;
      const foreign = isApiClientError(err) && err.code === "foreign_identity";
      setToast({
        tone: "error",
        message: foreign
          ? t("errors.foreignDeactivate")
          : teamErrorText(t, err),
      });
    },
  });

  const reactivateMutation = useMutation({
    mutationFn: (memberId: string) =>
      runWithStepUp(() => reactivateTeamMember(memberId)),
    onSuccess: async () => {
      setToast({ tone: "success", message: t("toasts.memberReactivated") });
      setConfirmAction(null);
      await queryClient.invalidateQueries({
        queryKey: queryKeys.adminTeam.all,
      });
    },
    onError: (err) => {
      setConfirmAction(null);
      if (isStepUpCancelledError(err)) return;
      setToast({ tone: "error", message: teamErrorText(t, err) });
    },
  });

  const resendMutation = useMutation({
    mutationFn: (invitationId: string) => resendInvitation(invitationId),
    onSuccess: async () => {
      setToast({ tone: "success", message: t("toasts.inviteResent") });
      await queryClient.invalidateQueries({
        queryKey: queryKeys.adminTeam.invitations,
      });
    },
    onError: (err) =>
      setToast({ tone: "error", message: getApiErrorMessage(err) }),
  });

  const revokeMutation = useMutation({
    mutationFn: (invitationId: string) => revokeInvitation(invitationId),
    onSuccess: async () => {
      setToast({ tone: "success", message: t("toasts.inviteRevoked") });
      setConfirmAction(null);
      await queryClient.invalidateQueries({
        queryKey: queryKeys.adminTeam.all,
      });
    },
    onError: (err) => {
      setToast({ tone: "error", message: getApiErrorMessage(err) });
      setConfirmAction(null);
    },
  });

  function setRoleMember(member: TeamMember | null) {
    setRoleError(null);
    setRoleMemberState(member);
  }

  function openResetMfa(member: TeamMember) {
    setResetMfaError(null);
    setResetMfaMember(member);
  }

  function changeSearch(value: string) {
    setSearchInput(value);
    setPage(1);
  }

  function changeRoleFilter(value: string | null) {
    setRoleFilter(value ?? "");
    setPage(1);
  }

  function changeStatusFilter(value: string | null) {
    setStatusFilter(value ?? "");
    setPage(1);
  }

  function handleConfirm() {
    if (!confirmAction) return;
    if (confirmAction.kind === "remove")
      removeMutation.mutate(confirmAction.member.member_id);
    else if (confirmAction.kind === "deactivate")
      deactivateMutation.mutate(confirmAction.member.member_id);
    else if (confirmAction.kind === "reactivate")
      reactivateMutation.mutate(confirmAction.member.member_id);
    else revokeMutation.mutate(confirmAction.invitation.invitation_id);
  }

  const isMutating =
    updateRoleMutation.isPending ||
    removeMutation.isPending ||
    deactivateMutation.isPending ||
    reactivateMutation.isPending;

  const members = membersQuery.data?.items ?? [];
  const membersTotal = membersQuery.data?.total ?? 0;

  const invitations = invitationsQuery.data?.items ?? [];
  return {
    t,
    state,
    queryClient,
    searchInput,
    changeSearch,
    searchQuery,
    roleFilter,
    changeRoleFilter,
    statusFilter,
    changeStatusFilter,
    isFiltered: Boolean(searchQuery || roleFilter || statusFilter),
    userId: state.session?.userId,
    roleMember,
    setRoleMember,
    roleError,
    openResetMfa,
    page,
    setPage,
    showInviteDialog,
    setShowInviteDialog,
    confirmAction,
    setConfirmAction,
    setPasswordMember,
    setSetPasswordMember,
    toast,
    setToast,
    capabilities,
    isAdmin,
    isOwner,
    resetMfaMember,
    setResetMfaMember,
    resetMfaError,
    resetMfaMutation,
    membersQuery,
    invitationsQuery,
    updateRoleMutation,
    removeMutation,
    deactivateMutation,
    reactivateMutation,
    resendMutation,
    revokeMutation,
    handleConfirm,
    isMutating,
    members,
    membersTotal,
    invitations,
  };
}

export type TeamController = ReturnType<typeof useTeamController>;
