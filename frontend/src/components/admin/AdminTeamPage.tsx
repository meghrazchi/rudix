"use client";

import { AdminPage } from "@/components/admin/kit/AdminPage";
import { Notice } from "@/components/admin/kit/Notice";
import { InvitationsSection } from "@/components/admin/team/InvitationsSection";
import { MembersSection } from "@/components/admin/team/MembersSection";
import { TeamModals } from "@/components/admin/team/TeamModals";
import { useTeamController } from "@/components/admin/team/useTeamController";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { Button } from "@/components/ui/Button";
import { Tabs } from "@/components/ui/Tabs";
import { isForbiddenError } from "@/lib/forbidden";

export function AdminTeamPage() {
  const ctl = useTeamController();
  const { t, state, isAdmin, membersQuery } = ctl;

  if (state.status === "loading") {
    return <LoadingState title={t("loading.team")} />;
  }

  if (!isAdmin) {
    return (
      <ForbiddenState
        title={t("errors.forbiddenTitle")}
        description={t("errors.forbidden")}
      />
    );
  }

  if (membersQuery.error && isForbiddenError(membersQuery.error)) {
    return (
      <ForbiddenState
        title={t("errors.accessDenied")}
        description={t("errors.noPermission")}
      />
    );
  }

  const { capabilities, toast, setToast, setShowInviteDialog } = ctl;
  const invite = () => setShowInviteDialog(true);
  const isAlone =
    membersQuery.isSuccess && ctl.membersTotal <= 1 && !ctl.isFiltered;
  return (
    <AdminPage
      page="members"
      actions={
        capabilities.inviteEnabled ? (
          <Button variant="primary" onClick={invite}>
            {t("inviteMember")}
          </Button>
        ) : undefined
      }
    >
      {toast ? (
        <Notice
          tone={toast.tone === "success" ? "success" : "danger"}
          onDismiss={() => setToast(null)}
        >
          {toast.message}
        </Notice>
      ) : null}
      {capabilities.inviteEnabled && isAlone ? (
        <Notice
          tone="info"
          action={
            <Button size="sm" onClick={invite}>
              {t("onboarding.action")}
            </Button>
          }
        >
          {t("onboarding.description")}
        </Notice>
      ) : null}
      <Tabs
        label={t("tabsLabel")}
        tabs={[
          {
            id: "members",
            label: t("members"),
            count: ctl.membersTotal || undefined,
            content: <MembersSection ctl={ctl} />,
          },
          {
            id: "invitations",
            label: t("invitations"),
            count: ctl.invitations.length || undefined,
            content: <InvitationsSection ctl={ctl} />,
          },
        ]}
      />
      <TeamModals ctl={ctl} />
    </AdminPage>
  );
}
