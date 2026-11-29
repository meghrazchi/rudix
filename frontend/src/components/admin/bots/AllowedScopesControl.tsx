"use client";

import { useTranslations } from "next-intl";

import { BOT_SCOPE_MODES, type BotScopeMode } from "@/lib/api/bots";

import { HELP_TEXT_CLASS } from "./styles";

type AllowedScopesControlProps = {
  allowedModes: BotScopeMode[];
  requireChannelMapping: boolean;
  disabled?: boolean;
  onChange: (next: {
    allowedModes: BotScopeMode[];
    requireChannelMapping: boolean;
  }) => void;
};

/** Which scope modes an ask may use, and whether unmapped channels are refused. */
export function AllowedScopesControl({
  allowedModes,
  requireChannelMapping,
  disabled = false,
  onChange,
}: AllowedScopesControlProps) {
  const t = useTranslations("adminBots.allowedScopes");

  const toggle = (mode: BotScopeMode, checked: boolean) => {
    const next = checked
      ? BOT_SCOPE_MODES.filter((m) => m === mode || allowedModes.includes(m))
      : allowedModes.filter((m) => m !== mode);
    // At least one mode must stay allowed (the API requires one).
    if (next.length === 0) {
      return;
    }
    onChange({ allowedModes: next, requireChannelMapping });
  };

  return (
    <fieldset className="space-y-2" disabled={disabled}>
      <legend className="text-sm font-semibold text-[#2a2640]">
        {t("title")}
      </legend>
      <p className={HELP_TEXT_CLASS}>{t("help")}</p>
      <div className="flex flex-wrap gap-4">
        {BOT_SCOPE_MODES.map((mode) => {
          const checked = allowedModes.includes(mode);
          return (
            <label
              key={mode}
              className="inline-flex items-center gap-2 text-sm text-[#2a2640]"
            >
              <input
                type="checkbox"
                checked={checked}
                disabled={checked && allowedModes.length === 1}
                onChange={(event) => toggle(mode, event.target.checked)}
              />
              {t(`modes.${mode}`)}
            </label>
          );
        })}
      </div>
      <label className="inline-flex items-center gap-2 text-sm text-[#2a2640]">
        <input
          type="checkbox"
          checked={requireChannelMapping}
          onChange={(event) =>
            onChange({
              allowedModes,
              requireChannelMapping: event.target.checked,
            })
          }
        />
        {t("requireMapping")}
      </label>
    </fieldset>
  );
}
