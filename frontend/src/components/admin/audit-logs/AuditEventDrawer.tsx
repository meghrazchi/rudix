"use client";

import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import {
  buildRelatedLinks,
  eventName,
  getActorLabel,
  summarizeBeforeAfter,
} from "@/components/admin/audit-logs/auditShared";
import { usePeople } from "@/components/admin/insights/use-people";
import { Disclosure, Facts } from "@/components/admin/kit/Section";
import { Drawer } from "@/components/ui/Overlay";
import type { SupportedLocale } from "@/i18n/routing";
import { sanitizeAuditMetadata } from "@/lib/admin-audit";
import type { AuditLogListItemResponse } from "@/lib/api/admin-usage";
import { sanitizeRequestId } from "@/lib/forbidden";
import { formatDateTime } from "@/lib/i18n-format";

function Raw({ value }: { value: unknown }) {
  return (
    <pre
      dir="ltr"
      className="border-app-border text-app-ink rounded-lg border p-3 text-start font-mono text-[13px] break-all whitespace-pre-wrap"
    >
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

/** One event: who, what, when; raw data only on demand and without secrets. */
export function AuditEventDrawer({
  event,
  onClose,
}: {
  event: AuditLogListItemResponse;
  onClose: () => void;
}) {
  const t = useTranslations("adminAuditLogs");
  const { nameOf } = usePeople();
  const locale = useLocale() as SupportedLocale;
  const metadata = sanitizeAuditMetadata(event.metadata);
  const change = summarizeBeforeAfter(metadata);
  const links = buildRelatedLinks(event, t);
  const id = (value: string | null | undefined) => (
    <span className="break-all">{value ?? "-"}</span>
  );
  return (
    <Drawer open title={eventName(event.action)} onClose={onClose}>
      <div className="space-y-6">
        <Facts
          items={[
            {
              label: t("actor"),
              value: id(getActorLabel(event, t("system"), nameOf)),
            },
            {
              label: t("time"),
              value: formatDateTime(event.created_at, locale),
            },
            { label: t("result"), value: t(event.result ?? "unknown") },
            { label: t("severity"), value: event.severity ?? "-" },
          ]}
        />
        {links.length > 0 ? (
          <ul className="space-y-2">
            {links.map((link) => (
              <li key={link.label}>
                <Link
                  href={link.href}
                  className="app-focus text-app-accent rounded font-medium hover:underline"
                >
                  {link.label}
                </Link>
              </li>
            ))}
          </ul>
        ) : null}
        {change.changedFields.length > 0 ? (
          <Facts
            columns={1}
            items={[
              {
                label: t("changedFields"),
                value: change.changedFields.join(", "),
              },
            ]}
          />
        ) : null}
        {(["before", "after"] as const).map((side) =>
          change[side] != null ? (
            <section key={side} aria-label={t(side)}>
              <h3 className="text-app-ink mb-2 font-medium">{t(side)}</h3>
              <Raw value={change[side]} />
            </section>
          ) : null,
        )}
        <div className="border-app-border border-b">
          <Disclosure label={t("technicalDetails")}>
            <div className="space-y-4">
              <Facts
                columns={1}
                items={[
                  { label: t("action"), value: id(event.action) },
                  { label: t("personId"), value: id(event.user_id) },
                  {
                    label: t("entity"),
                    value: id(
                      [event.resource_type, event.resource_id]
                        .filter(Boolean)
                        .join(" / ") || null,
                    ),
                  },
                  {
                    label: t("requestId"),
                    value: id(sanitizeRequestId(event.request_id)),
                  },
                  { label: t("ipAddress"), value: id(event.ip_address) },
                  { label: t("sessionId"), value: id(event.session_id) },
                  {
                    label: t("organization"),
                    value: id(event.organization_id),
                  },
                ]}
              />
              <Raw value={metadata} />
              <p className="text-app-ink-subtle">{t("exportNotice")}</p>
            </div>
          </Disclosure>
        </div>
      </div>
    </Drawer>
  );
}
