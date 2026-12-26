"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { BotRules } from "@/components/admin/bots/BotRules";
import { ChannelForm } from "@/components/admin/bots/ChannelForm";
import { useSaveBotConfig } from "@/components/admin/bots/use-bot-config";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Section } from "@/components/admin/kit/Section";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SectionState } from "@/components/ui/SectionState";
import type { TableColumn } from "@/components/ui/table/types";
import {
  getBotChannelScopes,
  type BotChannelScope,
  type BotInstallationConfig,
} from "@/lib/api/bots";
import { queryKeys } from "@/lib/api/query";

const idOf = (channel: BotChannelScope) => channel.channel_id;
const nameOf = (channel: BotChannelScope) =>
  channel.label || channel.channel_id;

/** Channels with their own sources, and what the bot accepts at all. */
export function BotChannels({ installationId }: { installationId: string }) {
  const query = useQuery({
    queryKey: queryKeys.adminBots.channelScopes(installationId),
    queryFn: () => getBotChannelScopes(installationId),
  });
  return (
    <SectionState
      isLoading={query.isLoading}
      error={query.error}
      onRetry={() => void query.refetch()}
    >
      {query.data ? (
        <>
          <Channels
            installationId={installationId}
            config={query.data.config}
          />
          <BotRules
            installationId={installationId}
            config={query.data.config}
          />
        </>
      ) : null}
    </SectionState>
  );
}

function Channels({
  installationId,
  config,
}: {
  installationId: string;
  config: BotInstallationConfig;
}) {
  const t = useTranslations("adminBots.channels");
  const [open, setOpen] = useState<
    | { kind: "form"; channel: BotChannelScope | null }
    | { kind: "remove"; channel: BotChannelScope }
    | null
  >(null);
  const save = useSaveBotConfig(installationId, () => setOpen(null));
  const show = (next: NonNullable<typeof open>) => {
    save.reset();
    setOpen(next);
  };
  const without = (id: string | undefined) =>
    config.channel_scopes.filter((channel) => channel.channel_id !== id);
  const columns = useMemo<TableColumn<BotChannelScope>[]>(
    () => [
      {
        id: "name",
        header: t("channel"),
        cell: (channel) => (
          <>
            <span className="block break-words">{nameOf(channel)}</span>
            {channel.label ? (
              <span
                dir="ltr"
                className="text-app-ink-subtle block text-[13px] font-normal"
              >
                {channel.channel_id}
              </span>
            ) : null}
          </>
        ),
      },
      {
        id: "collections",
        header: t("collections"),
        align: "end",
        cell: (channel) => channel.collection_ids.length,
      },
      {
        id: "documents",
        header: t("documentsShort"),
        align: "end",
        cell: (channel) => channel.document_ids.length,
      },
    ],
    [t],
  );
  return (
    <Section
      title={t("title")}
      description={t("explain")}
      actions={
        <Button onClick={() => show({ kind: "form", channel: null })}>
          {t("add")}
        </Button>
      }
    >
      <AdminTable
        label={t("title")}
        columns={columns}
        rows={config.channel_scopes}
        rowId={idOf}
        rowLabel={nameOf}
        rowActions={(channel) => [
          {
            label: t("edit"),
            onSelect: () => show({ kind: "form", channel }),
          },
          {
            label: t("remove"),
            danger: true,
            onSelect: () => show({ kind: "remove", channel }),
          },
        ]}
        isLoading={false}
        emptyTitle={t("empty")}
        emptyDescription={t(
          config.require_channel_mapping ? "emptyStrict" : "emptyOpen",
        )}
      />
      {open?.kind === "form" ? (
        <ChannelForm
          channel={open.channel}
          taken={without(open.channel?.channel_id).map(idOf)}
          pending={save.isPending}
          error={save.errorText}
          onSubmit={(channel) =>
            save.mutate({
              ...config,
              channel_scopes: open.channel
                ? config.channel_scopes.map((item) =>
                    item.channel_id === channel.channel_id ? channel : item,
                  )
                : [...config.channel_scopes, channel],
            })
          }
          onClose={() => setOpen(null)}
        />
      ) : null}
      {open?.kind === "remove" ? (
        <ConfirmDialog
          open
          title={t("removeTitle", { name: nameOf(open.channel) })}
          description={t(
            config.require_channel_mapping ? "removeStrict" : "removeOpen",
          )}
          confirmLabel={t("remove")}
          destructive
          pending={save.isPending}
          error={save.errorText}
          onConfirm={() =>
            save.mutate({
              ...config,
              channel_scopes: without(open.channel.channel_id),
            })
          }
          onClose={() => setOpen(null)}
        />
      ) : null}
    </Section>
  );
}
