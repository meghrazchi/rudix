"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { useSaveBotConfig } from "@/components/admin/bots/use-bot-config";
import { FormFooter } from "@/components/admin/kit/FormFooter";
import { Section } from "@/components/admin/kit/Section";
import { Checkbox } from "@/components/ui/Checkbox";
import {
  BOT_SCOPE_MODES,
  type BotInstallationConfig,
  type BotScopeMode,
} from "@/lib/api/bots";

type Rules = Pick<
  BotInstallationConfig,
  "allowed_scope_modes" | "require_channel_mapping"
>;

/** Which questions the bot accepts, and in which channels. */
export function BotRules({
  installationId,
  config,
}: {
  installationId: string;
  config: BotInstallationConfig;
}) {
  const t = useTranslations("adminBots.rules");
  const [draft, setDraft] = useState<Partial<Rules> | null>(null);
  const save = useSaveBotConfig(installationId, () => setDraft(null));
  const rules = { ...config, ...draft };
  const modes = rules.allowed_scope_modes;
  const set = (change: Partial<Rules>) => {
    save.reset();
    setDraft({ ...draft, ...change });
  };
  const toggle = (mode: BotScopeMode) =>
    set({
      allowed_scope_modes: BOT_SCOPE_MODES.filter(
        (item) => modes.includes(item) !== (item === mode),
      ),
    });
  return (
    <Section title={t("title")}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate(rules);
        }}
        className="space-y-5"
      >
        <Checkbox
          label={t("onlyListed")}
          description={t("onlyListedHint")}
          checked={rules.require_channel_mapping}
          onChange={(event) =>
            set({ require_channel_mapping: event.target.checked })
          }
        />
        <fieldset>
          <legend className="text-app-ink mb-2 text-sm font-medium">
            {t("modes")}
          </legend>
          <div className="grid gap-3 sm:grid-cols-2">
            {BOT_SCOPE_MODES.map((mode) => (
              <Checkbox
                key={mode}
                label={t(mode)}
                checked={modes.includes(mode)}
                onChange={() => toggle(mode)}
              />
            ))}
          </div>
          {modes.length === 0 ? (
            <p role="alert" className="text-app-danger mt-2 text-sm">
              {t("oneMode")}
            </p>
          ) : null}
        </fieldset>
        <FormFooter
          isDirty={draft !== null}
          canSave={modes.length > 0}
          pending={save.isPending}
          error={save.error}
          saved={save.isSuccess}
          onDiscard={() => setDraft(null)}
        />
      </form>
    </Section>
  );
}
