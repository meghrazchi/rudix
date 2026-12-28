import type { components } from "@/lib/api/generated/schema";
import type { Served } from "@/lib/api/schema-helpers";
import { apiRequest } from "@/lib/api/request";

/**
 * Email administration client (R09-05, v090-C1).
 *
 *   GET  /admin/email/status         (owner/admin)
 *   GET  /admin/email/templates      (owner/admin)
 *   POST /admin/email/preview        (owner/admin)
 *   POST /admin/email/test-send      (owner/admin; production: own address only)
 *   GET  /admin/email/delivery-logs  (owner/admin; filters)
 *   GET  /admin/email/preferences/me (every role)
 *   PUT  /admin/email/preferences/me (every role)
 */

type Schemas = components["schemas"];

export type EmailStatus = Served<Schemas["EmailStatusResponse"]>;
export type EmailTemplateList = Served<Schemas["EmailTemplateListResponse"]>;
export type EmailPreview = Served<Schemas["EmailPreviewResponse"]>;
export type EmailTestSendRequest = Schemas["TestSendRequest"];
/** Account emails exist in these languages; all others are in English. */
export type EmailLanguage = EmailTestSendRequest["language"];
export type EmailTestSendResponse = Served<Schemas["TestSendResponse"]>;
export type EmailDeliveryLogList = Served<
  Schemas["EmailDeliveryLogListResponse"]
>;
export type EmailDeliveryLogItem = Served<Schemas["EmailDeliveryLogItem"]>;
export type EmailEventType = Schemas["EmailEventType"];
export type EmailDeliveryStatus = Schemas["EmailDeliveryStatus"];
export type NotificationPreferences = Served<
  Schemas["NotificationPreferencesResponse"]
>;
export type NotificationPreference = NotificationPreferences["items"][number];

export const EMAIL_DELIVERY_STATUSES: readonly EmailDeliveryStatus[] = [
  "queued",
  "sent",
  "failed",
  "bounced",
  "unsubscribed",
];

export type EmailDeliveryLogFilters = {
  status?: EmailDeliveryStatus | "";
  event_type?: EmailEventType | "";
  recipient?: string;
  from?: string;
  to?: string;
  limit: number;
  offset: number;
};

const base = "/admin/email";

export function getEmailStatus(): Promise<EmailStatus> {
  return apiRequest<EmailStatus>(`${base}/status`);
}

export function listEmailTemplates(): Promise<EmailTemplateList> {
  return apiRequest<EmailTemplateList>(`${base}/templates`);
}

export function previewEmailTemplate(
  templateName: string,
  language: EmailLanguage,
): Promise<EmailPreview> {
  return apiRequest<EmailPreview>(`${base}/preview`, {
    method: "POST",
    body: JSON.stringify({
      template_name: templateName,
      language,
      context: {},
    }),
  });
}

export function sendTestEmail(
  body: EmailTestSendRequest,
): Promise<EmailTestSendResponse> {
  return apiRequest<EmailTestSendResponse>(`${base}/test-send`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

function toIso(value: string | undefined): string | undefined {
  if (!value) {
    return undefined;
  }
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? undefined : parsed.toISOString();
}

export function listEmailDeliveryLogs(
  filters: EmailDeliveryLogFilters,
): Promise<EmailDeliveryLogList> {
  return apiRequest<EmailDeliveryLogList>(`${base}/delivery-logs`, {
    query: {
      limit: filters.limit,
      offset: filters.offset,
      status: filters.status || undefined,
      event_type: filters.event_type || undefined,
      recipient: filters.recipient?.trim() || undefined,
      from: toIso(filters.from),
      to: toIso(filters.to),
    },
  });
}

export function getMyNotificationPreferences(): Promise<NotificationPreferences> {
  return apiRequest<NotificationPreferences>(`${base}/preferences/me`);
}

export function updateMyNotificationPreference(
  eventType: EmailEventType,
  emailEnabled: boolean,
): Promise<NotificationPreference> {
  return apiRequest<NotificationPreference>(`${base}/preferences/me`, {
    method: "PUT",
    body: JSON.stringify({
      event_type: eventType,
      email_enabled: emailEnabled,
    }),
  });
}
