"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { useTranslations } from "next-intl";

import { BotChannels } from "@/components/admin/bots/BotChannels";
import { BotPeople } from "@/components/admin/bots/BotPeople";
import { BotUsagePanel } from "@/components/admin/bots/BotUsagePanel";
import { TeamsForm } from "@/components/admin/bots/TeamsForm";
import { AdminPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { StateText } from "@/components/admin/kit/StateText";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { TableColumn } from "@/components/ui/table/types";
import {
  disconnectBotInstallation,
  listBotInstallations,
  safeSlackAuthorizeUrl,
  startSlackOAuth,
  type BotInstallation,
} from "@/lib/api/bots";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

const idOf = (bot: BotInstallation) => bot.id;
const nameOf = (bot: BotInstallation) =>
  bot.display_name || bot.external_workspace_id;
const isGone = (bot: BotInstallation) =>
  bot.status === "disabled" && !bot.credential.configured;
const goTo = (url: string) => window.location.assign(url);

type Props = {
  /** Injected in tests so the way to Slack can be observed. */
  navigate?: (url: string) => void;
};

/** Slack and Teams: who is connected, what each channel sees, who may ask. */
export function AdminBotsPage(props: Props) {
  const { state } = useAuthSession();
  return canViewAdminUsage(state.session?.role) ? (
    <Bots {...props} />
  ) : (
    <ForbiddenState />
  );
}

function Bots({ navigate = goTo }: Props) {
  const t = useTranslations("adminBots");
  const queryClient = useQueryClient();
  const [openId, setOpenId] = useState<string | null>(null);
  const [addingTeams, setAddingTeams] = useState(false);
  const [leaving, setLeaving] = useState<BotInstallation | null>(null);
  const query = useQuery({
    queryKey: queryKeys.adminBots.installations,
    queryFn: listBotInstallations,
  });
  const slack = useMutation({
    mutationFn: async () => {
      const { authorization_url } = await startSlackOAuth();
      return safeSlackAuthorizeUrl(authorization_url);
    },
    onSuccess: (url) => {
      if (url) navigate(url);
    },
  });
  const disconnect = useMutation({
    mutationFn: disconnectBotInstallation,
    onSuccess: () => {
      setLeaving(null);
      void queryClient.invalidateQueries({
        queryKey: queryKeys.adminBots.installations,
      });
    },
  });
  const bots = query.data?.items ?? [];
  const open = bots.find((bot) => bot.id === openId);

  const columns = useMemo<TableColumn<BotInstallation>[]>(
    () => [
      { id: "name", header: t("list.name"), cell: nameOf },
      {
        id: "app",
        header: t("list.app"),
        cell: (bot) => t(`list.${bot.provider}`),
      },
      {
        id: "status",
        header: t("list.status"),
        cell: (bot) => {
          if (isGone(bot)) return t("list.disconnected");
          return bot.credential.configured ? (
            t(bot.status === "enabled" ? "list.on" : "list.off")
          ) : (
            <StateText tone="warning" label={t("list.noSecret")} />
          );
        },
      },
      {
        id: "workspace",
        header: t("list.workspace"),
        cell: (bot) => <span dir="ltr">{bot.external_workspace_id}</span>,
      },
    ],
    [t],
  );
  const askToLeave = (bot: BotInstallation) => {
    disconnect.reset();
    setLeaving(bot);
  };

  return (
    <AdminPage
      page="bots"
      actions={
        open ? undefined : (
          <>
            <Button onClick={() => setAddingTeams(true)}>
              {t("teams.title")}
            </Button>
            <Button
              variant="primary"
              loading={slack.isPending}
              onClick={() => slack.mutate()}
            >
              {t("slack.connect")}
            </Button>
          </>
        )
      }
    >
      {slack.isError ? (
        <Notice tone="danger">{getApiErrorMessage(slack.error)}</Notice>
      ) : slack.isSuccess && !slack.data ? (
        <Notice tone="danger">{t("slack.unsafeUrl")}</Notice>
      ) : null}
      {open ? (
        <div className="space-y-8">
          <div className="space-y-3">
            <Button
              variant="ghost"
              size="sm"
              icon={
                <ArrowLeft
                  aria-hidden="true"
                  className="h-4 w-4 rtl:rotate-180"
                />
              }
              onClick={() => setOpenId(null)}
            >
              {t("list.back")}
            </Button>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-app-ink text-lg font-semibold">
                {nameOf(open)}
              </h2>
              {isGone(open) ? (
                <p className="text-app-ink-muted text-sm">
                  {t("list.disconnected")}
                </p>
              ) : (
                <Button onClick={() => askToLeave(open)}>
                  {t("disconnect.action")}
                </Button>
              )}
            </div>
          </div>
          <BotChannels installationId={open.id} />
          <BotPeople installationId={open.id} />
          <BotUsagePanel installationId={open.id} />
        </div>
      ) : (
        <AdminTable
          label={t("list.label")}
          columns={columns}
          rows={bots}
          rowId={idOf}
          rowLabel={nameOf}
          onRowOpen={(bot) => setOpenId(bot.id)}
          rowActions={(bot) => [
            { label: t("list.open"), onSelect: () => setOpenId(bot.id) },
            {
              label: t("disconnect.action"),
              danger: true,
              disabled: isGone(bot),
              onSelect: () => askToLeave(bot),
            },
          ]}
          isLoading={query.isLoading}
          error={query.error}
          onRetry={() => void query.refetch()}
          emptyTitle={t("list.empty")}
          emptyDescription={t("list.emptyHint")}
        />
      )}
      {addingTeams ? <TeamsForm onClose={() => setAddingTeams(false)} /> : null}
      {leaving ? (
        <ConfirmDialog
          open
          title={t("disconnect.title", { name: nameOf(leaving) })}
          description={t("disconnect.text")}
          confirmLabel={t("disconnect.action")}
          destructive
          pending={disconnect.isPending}
          error={
            disconnect.isError ? getApiErrorMessage(disconnect.error) : null
          }
          onConfirm={() => disconnect.mutate(leaving.id)}
          onClose={() => setLeaving(null)}
        />
      ) : null}
    </AdminPage>
  );
}
