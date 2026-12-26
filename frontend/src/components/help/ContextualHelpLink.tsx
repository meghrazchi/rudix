"use client";

import { CircleHelp } from "lucide-react";
import { useTranslations } from "next-intl";

import { useHelpCenter, type HelpTopic } from "@/lib/help-center-context";

type ContextualHelpLinkProps = {
  topic: HelpTopic;
  className?: string;
};

export function ContextualHelpLink({
  topic,
  className = "",
}: ContextualHelpLinkProps) {
  const { openHelpCenter } = useHelpCenter();
  const t = useTranslations("help");

  return (
    <button
      type="button"
      onClick={() => openHelpCenter(topic)}
      aria-label={t("openHelpForTopic")}
      title={t("openHelpForTopic")}
      className={`border-app-border bg-app-subtle text-app-ink-subtle hover:bg-app-subtle hover:text-app-accent focus-visible:ring-app-accent inline-flex h-5 w-5 items-center justify-center rounded-full border transition focus-visible:ring-2 focus-visible:outline-none ${className}`}
    >
      <CircleHelp
        aria-hidden="true"
        className="h-3.5 w-3.5 shrink-0"
        strokeWidth={2}
      />
    </button>
  );
}
