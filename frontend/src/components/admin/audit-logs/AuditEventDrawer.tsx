"use client";

import { Button } from "@/components/ui/Button";
import { sanitizeRequestId } from "@/lib/forbidden";
import {
  formatTimestamp,
  getActorLabel,
} from "@/components/admin/audit-logs/auditShared";
import { useAuditLogsController } from "@/components/admin/audit-logs/useAuditLogsController";

export function AuditEventDrawer({
  ctl,
}: {
  ctl: ReturnType<typeof useAuditLogsController>;
}) {
  const {
    t,
    drawerTop,
    selectedEvent,
    eventDrawerRef,
    closeSelectedEvent,
    selectedSanitizedMetadata,
    selectedBeforeAfter,
    selectedRelatedLinks,
  } = ctl;

  return (
    <>
      {selectedEvent ? (
        <>
          <button
            type="button"
            aria-label={t("closeEventDetails")}
            onClick={closeSelectedEvent}
            className="app-focus bg-app-accent absolute inset-0 z-10 rounded xl:bg-transparent"
          />
          <aside
            ref={eventDrawerRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="audit-event-details-title"
            className="border-app-border bg-app-surface absolute end-0 z-20 max-h-[min(78vh,720px)] w-full max-w-[430px] overflow-y-auto rounded-lg border p-4 shadow-2xl"
            style={{ top: `${drawerTop}px` }}
          >
            <>
              <div className="border-app-border mb-4 flex items-start justify-between gap-3 border-b pb-3">
                <div>
                  <p className="text-app-ink-muted text-[13px] font-semibold">
                    {t("eventDetails")}
                  </p>
                  <h3
                    id="audit-event-details-title"
                    className="text-app-ink mt-1 text-base font-semibold"
                  >
                    {selectedEvent.action}
                  </h3>
                </div>
                <Button
                  data-overlay-autofocus="true"
                  onClick={closeSelectedEvent}
                  size="sm"
                >
                  {t("close")}
                </Button>
              </div>

              <div className="border-app-success bg-app-success-soft text-app-success mb-4 rounded-lg border px-3 py-2 text-[13px] font-semibold">
                {t("verifiedRecord")}
              </div>

              <dl className="grid gap-2 text-sm">
                <div>
                  <dt className="text-app-ink-muted text-[13px] font-semibold">
                    {t("requestId")}
                  </dt>
                  <dd className="text-app-ink font-mono text-[13px]">
                    {sanitizeRequestId(selectedEvent.request_id) ?? "-"}
                  </dd>
                </div>
                <div>
                  <dt className="text-app-ink-muted text-[13px] font-semibold">
                    {t("organization")}
                  </dt>
                  <dd className="text-app-ink">
                    {selectedEvent.organization_id}
                  </dd>
                </div>
                <div>
                  <dt className="text-app-ink-muted text-[13px] font-semibold">
                    {t("actor")}
                  </dt>
                  <dd className="text-app-ink">
                    {getActorLabel(selectedEvent, t("system"))}
                  </dd>
                </div>
                <div>
                  <dt className="text-app-ink-muted text-[13px] font-semibold">
                    {t("resultSeverity")}
                  </dt>
                  <dd className="text-app-ink">
                    {(selectedEvent.result ?? "unknown").toUpperCase()} /{" "}
                    {selectedEvent.severity ?? "-"}
                  </dd>
                </div>
                <div>
                  <dt className="text-app-ink-muted text-[13px] font-semibold">
                    {t("ipSession")}
                  </dt>
                  <dd className="text-app-ink font-mono text-[13px]">
                    {selectedEvent.ip_address ?? "-"} /{" "}
                    {selectedEvent.session_id ?? "-"}
                  </dd>
                </div>
                <div>
                  <dt className="text-app-ink-muted text-[13px] font-semibold">
                    {t("timestamp")}
                  </dt>
                  <dd className="text-app-ink">
                    {formatTimestamp(selectedEvent.created_at)}
                  </dd>
                </div>
              </dl>

              {selectedRelatedLinks.length > 0 ? (
                <div className="mt-5">
                  <h4 className="text-app-ink-muted text-[13px] font-semibold">
                    {t("relatedLinks")}
                  </h4>
                  <div className="mt-2 grid gap-2">
                    {selectedRelatedLinks.map((link) => (
                      <Button
                        key={`${link.href}:${link.label}`}
                        href={link.href}
                      >
                        {link.label}
                      </Button>
                    ))}
                  </div>
                </div>
              ) : null}

              {selectedBeforeAfter &&
              (selectedBeforeAfter.before != null ||
                selectedBeforeAfter.after != null ||
                selectedBeforeAfter.changedFields.length > 0) ? (
                <div className="mt-5 space-y-3">
                  <h4 className="text-app-ink-muted text-[13px] font-semibold">
                    {t("beforeAfterSummary")}
                  </h4>
                  {selectedBeforeAfter.changedFields.length > 0 ? (
                    <div>
                      <p className="text-app-ink-muted text-[13px] font-semibold">
                        {t("changedFields")}
                      </p>
                      <p className="text-app-ink text-sm">
                        {selectedBeforeAfter.changedFields.join(", ")}
                      </p>
                    </div>
                  ) : null}
                  {selectedBeforeAfter.before != null ? (
                    <div>
                      <p className="text-app-danger text-[13px] font-semibold">
                        {t("before")}
                      </p>
                      <pre className="bg-app-accent text-app-danger mt-1 overflow-x-auto rounded-lg p-3 font-mono text-[13px]">
                        {JSON.stringify(selectedBeforeAfter.before, null, 2)}
                      </pre>
                    </div>
                  ) : null}
                  {selectedBeforeAfter.after != null ? (
                    <div>
                      <p className="text-app-success text-[13px] font-semibold">
                        {t("after")}
                      </p>
                      <pre className="bg-app-accent text-app-success mt-1 overflow-x-auto rounded-lg p-3 font-mono text-[13px]">
                        {JSON.stringify(selectedBeforeAfter.after, null, 2)}
                      </pre>
                    </div>
                  ) : null}
                </div>
              ) : null}

              <div className="mt-5">
                <h4 className="text-app-ink-muted text-[13px] font-semibold">
                  {t("sanitizedMetadata")}
                </h4>
                <pre className="border-app-border bg-app-surface text-app-ink mt-2 overflow-x-auto rounded-lg border p-3 text-[13px]">
                  {JSON.stringify(selectedSanitizedMetadata, null, 2)}
                </pre>
              </div>
            </>
          </aside>
        </>
      ) : null}
    </>
  );
}
