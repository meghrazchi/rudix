"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { listBotInstallations } from "@/lib/api/bots";
import { queryKeys } from "@/lib/api/query";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

import { AdminQueryError } from "./AdminQueryError";
import { ChannelScopesEditor } from "./ChannelScopesEditor";
import { DisconnectDialog } from "./DisconnectDialog";
import { InstallationList } from "./InstallationList";
import { SlackConnectButton } from "./SlackConnectButton";
import { CARD_CLASS, CARD_TITLE_CLASS } from "./styles";
import { TeamsInstallForm } from "./TeamsInstallForm";
import { UsagePanel } from "./UsagePanel";
import { UserMappingsTable } from "./UserMappingsTable";

type AdminBotsPageProps = {
  /** Injected in tests so the Slack redirect can be observed. */
  navigate?: (url: string) => void;
};

export function AdminBotsPage({ navigate }: AdminBotsPageProps = {}) {
  const t = useTranslations("adminBots");
  const { state } = useAuthSession();
  const isAdmin = canViewAdminUsage(state.session?.role);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const query = useQuery({
    queryKey: queryKeys.adminBots.installations,
    queryFn: listBotInstallations,
    enabled: isAdmin,
  });

  if (!isAdmin) {
    return (
      <section className="px-4 py-5 lg:px-8 lg:py-8">
        <ForbiddenState
          title={t("states.forbiddenTitle")}
          description={t("states.forbiddenDescription")}
          compact={false}
        />
      </section>
    );
  }

  const installations = query.data?.items ?? [];
  const selected =
    installations.find((item) => item.id === selectedId) ??
    installations[0] ??
    null;

  return (
    <section className="space-y-6 px-4 py-5 lg:px-8 lg:py-8">
      <header className={CARD_CLASS}>
        <p className="mb-1 text-xs font-bold tracking-[0.18em] text-[#5d58a8] uppercase">
          {t("header.eyebrow")}
        </p>
        <h1 className="mb-2 text-2xl font-extrabold text-[#2a2640] lg:text-3xl">
          {t("header.title")}
        </h1>
        <p className="max-w-3xl text-sm text-[#68647b]">
          {t("header.description")}
        </p>
      </header>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className={CARD_CLASS} aria-labelledby="bot-slack-title">
          <h2 id="bot-slack-title" className={CARD_TITLE_CLASS}>
            {t("slack.title")}
          </h2>
          <SlackConnectButton navigate={navigate} />
        </section>
        <section className={CARD_CLASS} aria-labelledby="bot-teams-title">
          <h2 id="bot-teams-title" className={CARD_TITLE_CLASS}>
            {t("teams.title")}
          </h2>
          <TeamsInstallForm onInstalled={setSelectedId} />
        </section>
      </div>

      {query.isLoading ? (
        <LoadingState compact title={t("states.loading")} />
      ) : query.isError ? (
        <AdminQueryError
          error={query.error}
          compact={false}
          onRetry={() => void query.refetch()}
        />
      ) : (
        <InstallationList
          installations={installations}
          selectedId={selected?.id ?? null}
          onSelect={setSelectedId}
        />
      )}

      {selected ? (
        <div className="space-y-6" key={selected.id}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-xl font-bold text-[#2a2640]">
              {t("selectedTitle", {
                name: selected.display_name || selected.external_workspace_id,
              })}
            </h2>
            <DisconnectDialog installation={selected} />
          </div>
          <ChannelScopesEditor installationId={selected.id} />
          <UserMappingsTable installationId={selected.id} />
          <UsagePanel installationId={selected.id} />
        </div>
      ) : null}
    </section>
  );
}
