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
        <ul className="divide-y divide-[#ece9f8]">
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
                  <p className="truncate text-sm font-semibold text-[#2a2640]">
                    {name}
                  </p>
                  <p className="text-xs text-[#68647b]">
                    {t(`provider.${installation.provider}`)} ·{" "}
                    {installation.external_workspace_id}
                  </p>
                </div>
                <span
                  className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
                    installation.status === "enabled"
                      ? "bg-emerald-50 text-emerald-700"
                      : "bg-slate-100 text-slate-600"
                  }`}
                >
                  {t(`status.${installation.status}`)}
                </span>
                <span className="text-xs text-[#68647b]">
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
                      ? "bg-[#3525cd] text-white"
                      : "border border-[#d2cee6] text-[#2a2640] hover:bg-[#f5f3ff]"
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
