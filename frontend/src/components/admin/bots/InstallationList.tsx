"use client";

import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/states/EmptyState";
import type { BotInstallation } from "@/lib/api/bots";

import { CARD_CLASS, CARD_TITLE_CLASS } from "./styles";

type InstallationListProps = {
  installations: BotInstallation[];
  selectedId: string | null;
  onSelect: (installationId: string) => void;
};

export function InstallationList({
  installations,
  selectedId,
  onSelect,
}: InstallationListProps) {
  const t = useTranslations("adminBots.installations");

  return (
    <section className={CARD_CLASS} aria-labelledby="bot-installations-title">
      <h2 id="bot-installations-title" className={CARD_TITLE_CLASS}>
        {t("title")}
      </h2>
      {installations.length === 0 ? (
        <EmptyState
          compact
          title={t("emptyTitle")}
          description={t("emptyDescription")}
        />
      ) : (
        <ul className="divide-app-border divide-y">
          {installations.map((installation) => {
            const selected = installation.id === selectedId;
            const name =
              installation.display_name || installation.external_workspace_id;
            return (
              <li
                key={installation.id}
                className="flex flex-wrap items-center gap-3 py-3"
              >
                <div className="min-w-0 flex-1">
                  <p className="text-app-ink truncate text-sm font-semibold">
                    {name}
                  </p>
                  <p className="text-app-ink-muted text-[13px]">
                    {t(`provider.${installation.provider}`)} ·{" "}
                    {installation.external_workspace_id}
                  </p>
                </div>
                <span
                  className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
                    installation.status === "enabled"
                      ? "bg-app-success-soft text-app-success"
                      : "bg-app-muted text-app-ink-muted"
                  }`}
                >
                  {t(`status.${installation.status}`)}
                </span>
                <span className="text-app-ink-muted text-[13px]">
                  {installation.credential.configured
                    ? t("credentialConfigured")
                    : t("credentialMissing")}
                </span>
                <button
                  type="button"
                  aria-pressed={selected}
                  onClick={() => onSelect(installation.id)}
                  className={`rounded-lg px-3 py-1.5 text-sm font-semibold ${
                    selected
                      ? "bg-app-accent text-app-on-accent"
                      : "border-app-border text-app-ink hover:bg-app-subtle border"
                  }`}
                >
                  {selected ? t("selected") : t("manage", { name })}
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
