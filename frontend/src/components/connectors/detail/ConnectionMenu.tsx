"use client";

import { useState } from "react";
import {
  KeyRound,
  MoreHorizontal,
  Pause,
  Play,
  RotateCcw,
  Unplug,
} from "lucide-react";
import { useTranslations } from "next-intl";

import type { ConnectionActions } from "@/components/connectors/detail/use-connection-detail";
import { MenuItem } from "@/components/documents/MenuItem";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Popover } from "@/components/ui/Popover";
import type { SyncJob } from "@/lib/api/connector-sync";

type Asked = "fullResync" | "disconnect";

/** Less frequent actions of a connection; the far-reaching ones ask first. */
export function ConnectionMenu({
  name,
  job,
  actions,
}: {
  name: string;
  job: SyncJob | undefined;
  actions: ConnectionActions;
}) {
  const t = useTranslations("connectors.detail");
  const [asked, setAsked] = useState<Asked | null>(null);
  const isJobActive = job?.status === "active";
  const { reconnect, fullResync, disconnect, setSchedule } = actions;

  return (
    <>
      <Popover
        label={t("actions.more")}
        icon={<MoreHorizontal aria-hidden="true" className="h-4 w-4" />}
      >
        {(close) => {
          const closeAnd = (action: () => void) => () => {
            close();
            action();
          };
          return (
            <div className="w-60 p-1">
              {job ? (
                <MenuItem
                  icon={
                    isJobActive ? (
                      <Pause aria-hidden="true" />
                    ) : (
                      <Play aria-hidden="true" />
                    )
                  }
                  label={t(isJobActive ? "schedule.pause" : "schedule.resume")}
                  disabled={setSchedule.isPending}
                  onClick={closeAnd(() =>
                    setSchedule.mutate({
                      jobId: job.id,
                      status: isJobActive ? "paused" : "active",
                    }),
                  )}
                />
              ) : null}
              <MenuItem
                icon={<KeyRound aria-hidden="true" />}
                label={t(
                  reconnect.isPending
                    ? "actions.reconnecting"
                    : "actions.reconnect",
                )}
                disabled={reconnect.isPending}
                onClick={closeAnd(() => reconnect.mutate())}
              />
              <MenuItem
                icon={<RotateCcw aria-hidden="true" />}
                label={t(
                  fullResync.isPending
                    ? "actions.queuing"
                    : "actions.fullResync",
                )}
                disabled={fullResync.isPending}
                onClick={closeAnd(() => setAsked("fullResync"))}
              />
              <MenuItem
                danger
                icon={<Unplug aria-hidden="true" />}
                label={t(
                  disconnect.isPending
                    ? "actions.disconnecting"
                    : "actions.disconnect",
                )}
                disabled={disconnect.isPending}
                onClick={closeAnd(() => setAsked("disconnect"))}
              />
            </div>
          );
        }}
      </Popover>
      {asked ? (
        <ConfirmDialog
          open
          destructive={asked === "disconnect"}
          title={t(`confirm.${asked}Title`, { name })}
          description={t(`confirm.${asked}`)}
          confirmLabel={t(`actions.${asked}`)}
          onClose={() => setAsked(null)}
          onConfirm={() => {
            setAsked(null);
            actions[asked].mutate();
          }}
        />
      ) : null}
    </>
  );
}
