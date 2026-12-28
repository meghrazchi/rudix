"use client";

import { useTranslations } from "next-intl";

const EVENT_KEYS: Record<string, string> = {
  "document.indexed": "documentIndexed",
  "document.failed": "documentFailed",
  "document.deleted": "documentDeleted",
  "evaluation.completed": "evaluationCompleted",
  "evaluation.failed": "evaluationFailed",
  "feedback.created": "feedbackCreated",
  "connector.sync_failed": "connectorSyncFailed",
  "quota.reached": "quotaReached",
  "ai_security.issue_opened": "aiSecurityIssueOpened",
};

/** An event in words; an unknown one stays as it is. */
export function useEventName() {
  const t = useTranslations("adminWebhooks.events");
  return (event: string) => (EVENT_KEYS[event] ? t(EVENT_KEYS[event]) : event);
}
