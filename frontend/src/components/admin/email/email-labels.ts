"use client";

import { useTranslations } from "next-intl";

/** Templates that are not named after the event they report. */
const EVENT_OF_TEMPLATE: Record<string, string> = {
  invite: "invite_received",
  upload_failure: "upload_failed",
  connector_sync_failure: "connector_sync_failed",
  verify_email: "email_verification",
};

/** Kinds of messages and names of templates in words. */
export function useEmailLabels() {
  const events = useTranslations("notificationCenter.emailEvents");
  const templates = useTranslations("adminEmail.templateNames");
  const eventLabel = (event: string) =>
    events.has(event) ? events(event) : event.replace(/_/g, " ");
  return {
    eventLabel,
    templateLabel: (file: string) => {
      const name = file.replace(/\.html$/, "");
      return templates.has(name)
        ? templates(name)
        : eventLabel(EVENT_OF_TEMPLATE[name] ?? name);
    },
  };
}
