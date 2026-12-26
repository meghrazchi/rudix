"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { CopyField } from "@/components/admin/kit/CopyField";
import { Notice } from "@/components/admin/kit/Notice";
import { RowMenu, type MenuAction } from "@/components/admin/kit/RowMenu";
import { Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  checkDomainVerification,
  deleteDomainVerification,
  initiateDomainVerification,
  listDomainVerifications,
  type DomainVerification,
} from "@/lib/api/scim";
import { isForbiddenError } from "@/lib/forbidden";

export const DOMAINS_KEY = ["scim-domain-verifications"] as const;
const TONES = {
  pending: "warning",
  verified: "neutral",
  failed: "danger",
} as const;

/** Domains of the organization and the DNS record that proves each one. */
export function DomainsSection({ isOwner }: { isOwner: boolean }) {
  const t = useTranslations("adminScim");
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [record, setRecord] = useState<DomainVerification | null>(null);
  const [removing, setRemoving] = useState<DomainVerification | null>(null);

  const domainsQuery = useQuery({
    queryKey: DOMAINS_KEY,
    queryFn: listDomainVerifications,
    retry: (count, error) => !isForbiddenError(error) && count < 2,
  });
  const change = (
    update: (domains: DomainVerification[]) => DomainVerification[],
  ) =>
    queryClient.setQueryData(
      DOMAINS_KEY,
      (current: DomainVerification[] | undefined) => update(current ?? []),
    );
  const addMutation = useMutation({
    mutationFn: (domain: string) => initiateDomainVerification({ domain }),
    onSuccess: (added) => {
      change((domains) => [
        added,
        ...domains.filter((domain) => domain.id !== added.id),
      ]);
      setName("");
      setRecord(added);
    },
  });
  const checkMutation = useMutation({
    mutationFn: checkDomainVerification,
    onSuccess: (result) =>
      change((domains) =>
        domains.map((domain) =>
          domain.id === result.id ? { ...domain, ...result } : domain,
        ),
      ),
  });
  const removeMutation = useMutation({
    mutationFn: deleteDomainVerification,
    onSuccess: (_, id) => {
      change((domains) => domains.filter((domain) => domain.id !== id));
      setRemoving(null);
    },
  });

  const rowActions = (domain: DomainVerification): MenuAction[] => [
    ...(domain.status === "verified"
      ? []
      : [
          {
            label: t("actions.checkDns"),
            disabled: checkMutation.isPending,
            onSelect: () => checkMutation.mutate(domain.id),
          },
        ]),
    { label: t("actions.instructions"), onSelect: () => setRecord(domain) },
    {
      label: t("actions.remove"),
      danger: true,
      onSelect: () => {
        removeMutation.reset();
        setRemoving(domain);
      },
    },
  ];

  const domains = domainsQuery.data ?? [];
  return (
    <Section title={t("domains.title")} description={t("domains.description")}>
      <div className="space-y-4">
        {isOwner ? (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              addMutation.mutate(name.trim());
            }}
            className="flex max-w-lg items-end gap-2"
          >
            <div className="flex-1">
              <Field label={t("domains.domain")}>
                <Input
                  dir="ltr"
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="example.com"
                />
              </Field>
            </div>
            <Button
              type="submit"
              loading={addMutation.isPending}
              disabled={!name.trim()}
            >
              {t("actions.addDomain")}
            </Button>
          </form>
        ) : null}
        {[addMutation, checkMutation].map((mutation, index) =>
          mutation.isError ? (
            <Notice
              key={index}
              tone="danger"
              onDismiss={() => mutation.reset()}
            >
              {getApiErrorMessage(mutation.error)}
            </Notice>
          ) : null,
        )}
        <SectionState
          isLoading={domainsQuery.isLoading}
          error={domainsQuery.error}
          onRetry={() => void domainsQuery.refetch()}
          isEmpty={domains.length === 0}
          emptyTitle={t("domains.empty")}
        >
          <ul className="border-app-border border-t text-sm">
            {domains.map((domain) => (
              <li
                key={domain.id}
                className="border-app-border flex items-start justify-between gap-4 border-b py-3"
              >
                <div className="min-w-0">
                  <p className="text-app-ink font-medium break-all">
                    {domain.domain}
                  </p>
                  <p className="text-app-ink-muted mt-0.5 flex flex-wrap gap-x-3">
                    <StateText
                      tone={TONES[domain.status]}
                      label={t(`domainStatuses.${domain.status}`)}
                    />
                    {domain.last_checked_at ? (
                      <span className="text-app-ink-subtle">
                        {t("domains.lastChecked")}{" "}
                        <When value={domain.last_checked_at} />
                      </span>
                    ) : null}
                  </p>
                  {domain.failure_reason ? (
                    <p className="text-app-danger mt-0.5">
                      {domain.failure_reason}
                    </p>
                  ) : null}
                </div>
                {isOwner ? (
                  <RowMenu name={domain.domain} actions={rowActions(domain)} />
                ) : null}
              </li>
            ))}
          </ul>
        </SectionState>
      </div>

      {record ? (
        <Dialog
          open
          onClose={() => setRecord(null)}
          title={t("domains.recordTitle", { domain: record.domain })}
          description={t("domains.dnsInstructions")}
          footer={
            <Button variant="primary" onClick={() => setRecord(null)}>
              {t("actions.done")}
            </Button>
          }
        >
          <div className="space-y-4">
            <CopyField
              label={t("domains.name")}
              value={record.txt_record_name}
            />
            <CopyField
              label={t("domains.value")}
              value={record.txt_record_value}
            />
            <p className="text-app-ink-muted">{t("domains.propagationHelp")}</p>
          </div>
        </Dialog>
      ) : null}
      {removing ? (
        <ConfirmDialog
          open
          title={t("domains.removeTitle", { domain: removing.domain })}
          description={t("domains.removeDescription")}
          confirmLabel={t("actions.remove")}
          pending={removeMutation.isPending}
          error={
            removeMutation.isError
              ? getApiErrorMessage(removeMutation.error)
              : null
          }
          onConfirm={() => removeMutation.mutate(removing.id)}
          onClose={() => setRemoving(null)}
        />
      ) : null}
    </Section>
  );
}
