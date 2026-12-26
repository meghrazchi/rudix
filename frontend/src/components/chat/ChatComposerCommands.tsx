import clsx from "clsx";
import { useTranslations } from "next-intl";

import { ContextualHelpLink } from "@/components/help/ContextualHelpLink";
import type { AnswerLanguageMode } from "@/components/chat/chat-types";
import { Select } from "@/components/ui/Input";

/**
 * Additional composer settings popover (top-k, answer language, rerank and
 * agentic mode). The composer has no slash-command menu; these are the
 * composer's command controls.
 */
export function ChatComposerCommands({
  side,
  topK,
  minTopK,
  maxTopK,
  setTopK,
  answerLanguage,
  setAnswerLanguage,
  rerank,
  setRerank,
  agenticChatEnabled,
  agenticMode,
  setAgenticMode,
  hasConnectorScopeSelection,
}: {
  side: "above" | "below";
  topK: number;
  minTopK: number;
  maxTopK: number;
  setTopK: (value: number) => void;
  answerLanguage: AnswerLanguageMode;
  setAnswerLanguage: (value: AnswerLanguageMode) => void;
  rerank: boolean;
  setRerank: (value: boolean) => void;
  agenticChatEnabled: boolean;
  agenticMode: boolean;
  setAgenticMode: (value: boolean) => void;
  hasConnectorScopeSelection: boolean;
}) {
  const t = useTranslations("chat.composer");
  const tLang = useTranslations("languageSwitcher");

  const answerLanguageOptions: ReadonlyArray<{
    value: AnswerLanguageMode;
    label: string;
  }> = [
    { value: "auto", label: t("answerAuto") },
    { value: "same_as_question", label: t("answerMatchQuestion") },
    { value: "en", label: tLang("en") },
    { value: "de", label: tLang("de") },
    { value: "es", label: tLang("es") },
    { value: "fr", label: tLang("fr") },
  ];

  return (
    <div
      role="group"
      aria-label={t("additionalSettingsTitle")}
      className={clsx(
        "border-app-border bg-app-surface absolute inset-x-0 z-30 max-h-[min(26rem,60vh)] space-y-4 overflow-y-auto rounded-xl border p-4 shadow-lg sm:end-auto sm:w-88",
        side === "above" ? "bottom-full mb-2" : "top-full mt-2",
      )}
    >
      <div>
        <label
          htmlFor="answer-language"
          className="text-app-ink flex items-center gap-2 text-sm"
        >
          {t("answerLabel")}
          <ContextualHelpLink topic="multilingual" />
        </label>
        <Select
          id="answer-language"
          value={answerLanguage}
          onChange={(event) =>
            setAnswerLanguage(event.target.value as AnswerLanguageMode)
          }
          aria-label={t("answerLanguageAriaLabel")}
          className="mt-1.5"
        >
          {answerLanguageOptions.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </Select>
      </div>

      <div>
        <div className="flex items-center justify-between gap-2 text-sm">
          <label htmlFor="top-k-slider" className="text-app-ink">
            {t("topKLabel")}
          </label>
          <span className="text-app-ink-muted tabular-nums">{topK}</span>
        </div>
        <input
          id="top-k-slider"
          type="range"
          min={minTopK}
          max={maxTopK}
          value={topK}
          onChange={(event) => {
            // A range input's value is always numeric.
            const parsed = Number.parseInt(event.target.value, 10);
            setTopK(Math.min(maxTopK, Math.max(minTopK, parsed)));
          }}
          className="app-focus accent-app-accent mt-1.5 w-full cursor-pointer"
        />
      </div>

      <SettingCheckbox
        label={t("rerankLabel")}
        description={t("rerankDescription")}
        checked={rerank}
        onChange={setRerank}
      />
      <SettingCheckbox
        label={t("agenticLabel")}
        description={
          agenticChatEnabled ? t("agenticDescription") : t("agenticDisabled")
        }
        checked={agenticMode}
        disabled={!agenticChatEnabled}
        onChange={setAgenticMode}
      />
      {agenticChatEnabled && hasConnectorScopeSelection ? (
        <p className="text-app-ink-muted text-xs">
          {t("agenticConnectorWarning")}
        </p>
      ) : null}
    </div>
  );
}

function SettingCheckbox({
  label,
  description,
  checked,
  disabled = false,
  onChange,
}: {
  label: string;
  description: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="flex cursor-pointer items-start gap-3 has-disabled:cursor-not-allowed has-disabled:opacity-60">
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
        className="app-focus accent-app-accent mt-0.5 h-4 w-4 shrink-0"
      />
      <span>
        <span className="text-app-ink block text-sm">{label}</span>
        <span className="text-app-ink-muted block text-xs">{description}</span>
      </span>
    </label>
  );
}
