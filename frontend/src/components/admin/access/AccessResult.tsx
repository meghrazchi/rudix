"use client";

import { Check, X } from "lucide-react";
import { useTranslations } from "next-intl";

import { Disclosure, Section } from "@/components/admin/kit/Section";
import { useAccessWords } from "@/components/admin/permissions/permissionsShared";
import { Button } from "@/components/ui/Button";
import type {
  ExtendedStatus,
  SimulateAccessResponse,
} from "@/lib/api/access-debugger";

const STATUS: Record<ExtendedStatus, { key: string; allowed: boolean }> = {
  allowed: { key: "allowed", allowed: true },
  inherited: { key: "inherited", allowed: true },
  denied: { key: "denied", allowed: false },
  restricted: { key: "restricted", allowed: false },
  unavailable: { key: "unavailable", allowed: false },
  stale_acl: { key: "staleAcl", allowed: false },
  unknown: { key: "unknown", allowed: false },
};

const LAYER_KEYS: Record<string, string> = {
  organization_membership: "organizationMembership",
  role: "rolePermissions",
  custom_permission: "customPermission",
  collection_policy: "collectionPolicy",
  document_acl: "resourceAcl",
  connector_acl: "connectorAcl",
  source_ownership: "sourceOwnership",
  graph_acl: "graphAcl",
  share_policy: "sharePolicy",
  system_policy: "systemPolicy",
};

/** Pages the backend names by their old address. */
const PAGE_LINKS: Record<string, { key: string; href: string }> = {
  "/admin/audit-logs": { key: "auditLogs", href: "/admin/security/audit-log" },
  "/admin/permissions": {
    key: "accessManagement",
    href: "/admin/people/roles?tab=access",
  },
};

/** The decision first, then why, then what to change; raw details last. */
export function AccessResult({ result }: { result: SimulateAccessResponse }) {
  const t = useTranslations("adminAccessDebugger");
  const { resourceName, actionName } = useAccessWords();
  const status = STATUS[result.extended_status] ?? STATUS.unknown;
  const Icon = status.allowed ? Check : X;
  return (
    <div
      className="border-app-border space-y-8 border-t pt-6"
      data-testid="result-panel"
      aria-live="polite"
    >
      <div className="flex items-start gap-3">
        <Icon
          aria-hidden="true"
          className={`mt-1 h-5 w-5 shrink-0 ${
            status.allowed ? "text-app-success" : "text-app-danger"
          }`}
        />
        <div className="min-w-0">
          <h2 className="text-app-ink text-lg font-semibold">
            {t(`statuses.${status.key}`)}
          </h2>
          <p className="text-app-ink-muted mt-1 text-sm break-words">
            <span className="text-app-ink">
              {result.subject_display_name ?? result.subject_email}
            </span>{" "}
            ({result.subject_role}) · {actionName(result.action)} ·{" "}
            {resourceName(result.resource_type)}
            {result.resource_id ? ` ${result.resource_id}` : ""}
          </p>
        </div>
      </div>

      {result.remediation.length > 0 ? (
        <Section title={t("result.howToGrant")}>
          <ul className="text-app-ink list-disc space-y-1.5 ps-5 text-sm">
            {result.remediation.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ul>
        </Section>
      ) : null}

      {result.reason_chain.length > 0 ? (
        <Section title={t("result.reasonChain")}>
          <ol className="border-app-border border-t text-sm">
            {result.reason_chain.map((entry, index) => (
              <li
                key={index}
                className="border-app-border flex items-start justify-between gap-4 border-b py-2.5"
              >
                <div className="min-w-0">
                  <p className="text-app-ink">
                    {LAYER_KEYS[entry.layer]
                      ? t(`layers.${LAYER_KEYS[entry.layer]}`)
                      : entry.layer}
                  </p>
                  {entry.detail ? (
                    <p className="text-app-ink-subtle">{entry.detail}</p>
                  ) : null}
                </div>
                <Outcome outcome={entry.outcome} />
              </li>
            ))}
          </ol>
        </Section>
      ) : null}

      {result.troubleshooting_links.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {result.troubleshooting_links.map((link) => {
            const page = PAGE_LINKS[link.href];
            return (
              <Button key={link.href} href={page?.href ?? link.href} size="sm">
                {page ? t(`links.${page.key}`) : link.label}
              </Button>
            );
          })}
        </div>
      ) : null}

      <div className="border-app-border border-b">
        {result.effective_permissions.length > 0 ? (
          <Disclosure
            label={t("result.effectivePermissions", {
              count: result.effective_permissions.length,
            })}
          >
            <ul className="text-app-ink-muted columns-2 text-sm">
              {result.effective_permissions.map((permission) => (
                <li key={permission} className="py-0.5 break-words">
                  {permission}
                </li>
              ))}
            </ul>
          </Disclosure>
        ) : null}
        <Disclosure label={t("result.technical")}>
          <dl className="text-app-ink-muted space-y-1 text-sm break-words">
            <div>
              {t("result.rule")}: {result.matched_rule}
            </div>
            {result.deny_reason ? (
              <div>
                {t("result.reason")}: {result.deny_reason}
              </div>
            ) : null}
            <div>
              {t("result.requestId")}: {result.request_id}
            </div>
          </dl>
          {result.trace.length > 0 ? (
            <ol
              aria-label={t("result.policyTrace", {
                count: result.trace.length,
              })}
              className="border-app-border mt-4 border-t text-sm"
            >
              {result.trace.map((step, index) => (
                <li
                  key={index}
                  className="border-app-border flex justify-between gap-4 border-b py-2"
                >
                  <span className="min-w-0 break-words">
                    {step.rule}
                    {step.detail ? (
                      <span className="text-app-ink-subtle">
                        {" "}
                        ({step.detail})
                      </span>
                    ) : null}
                  </span>
                  <Outcome outcome={step.outcome} />
                </li>
              ))}
            </ol>
          ) : null}
        </Disclosure>
      </div>
    </div>
  );
}

function Outcome({ outcome }: { outcome: string }) {
  const t = useTranslations("adminAccessDebugger");
  const tone =
    outcome === "allow"
      ? "text-app-success font-medium"
      : outcome === "deny"
        ? "text-app-danger font-medium"
        : "text-app-ink-subtle";
  return <span className={`shrink-0 ${tone}`}>{t(`outcomes.${outcome}`)}</span>;
}
