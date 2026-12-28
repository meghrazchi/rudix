"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { Disclosure } from "@/components/admin/kit/Section";
import {
  toDraft,
  toRequest,
  trimOrNull,
  type SsoDraft,
} from "@/components/admin/sso/draft";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  testSSOConnection,
  upsertSSOConfig,
  type SSOConfig,
} from "@/lib/api/sso";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";

export const SSO_KEY = ["sso-config"] as const;

/** Sets up single sign-on, or changes the given configuration. */
export function SsoForm({
  config,
  onDone,
}: {
  config: SSOConfig | null;
  /** Saved or cancelled. */
  onDone: () => void;
}) {
  const t = useTranslations("adminSso");
  const queryClient = useQueryClient();
  const { runWithStepUp } = useStepUp();
  const [draft, setDraft] = useState<SsoDraft>(() => toDraft(config));
  const text = (key: keyof SsoDraft) => ({
    value: draft[key] as string,
    onChange: (event: { target: { value: string } }) =>
      setDraft((current) => ({ ...current, [key]: event.target.value })),
  });

  const saveMutation = useMutation({
    mutationFn: () => runWithStepUp(() => upsertSSOConfig(toRequest(draft))),
    onSuccess: (updated) => {
      queryClient.setQueryData(SSO_KEY, updated);
      onDone();
    },
  });
  const testMutation = useMutation({
    mutationFn: () =>
      testSSOConnection({
        idp_metadata_url: trimOrNull(draft.idp_metadata_url),
        idp_metadata_xml:
          draft.input_mode === "xml"
            ? trimOrNull(draft.idp_metadata_xml)
            : null,
        idp_sso_url: trimOrNull(draft.idp_sso_url),
      }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: SSO_KEY }),
  });
  const busy = saveMutation.isPending || testMutation.isPending;
  const failed =
    saveMutation.isError && !isStepUpCancelledError(saveMutation.error)
      ? saveMutation.error
      : testMutation.error;
  const test = testMutation.data;

  const wasEnabled = config?.enabled ?? false;
  const warning =
    draft.enabled && !wasEnabled
      ? "enable"
      : !draft.enabled && wasEnabled
        ? "disable"
        : draft.enabled && draft.domain.trim() !== config?.domain
          ? "domain"
          : null;

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        saveMutation.mutate();
      }}
      className="space-y-5"
    >
      <div className="grid gap-5 sm:grid-cols-2">
        <Field
          label={t("fields.emailDomain")}
          hint={t("hints.emailDomain")}
          required
        >
          <Input {...text("domain")} disabled={busy} dir="ltr" />
        </Field>
        <Field label={t("fields.ssoType")}>
          <Select {...text("sso_type")} disabled={busy}>
            <option value="saml">SAML 2.0</option>
            <option value="oidc">OIDC</option>
          </Select>
        </Field>
      </div>

      <Field label={t("form.metadataInput")}>
        <Select {...text("input_mode")} disabled={busy}>
          <option value="url">{t("form.metadataUrl")}</option>
          <option value="xml">{t("form.pasteXml")}</option>
        </Select>
      </Field>
      {draft.input_mode === "url" ? (
        <Field label={t("fields.idpMetadataUrl")} hint={t("hints.metadataUrl")}>
          <Input
            {...text("idp_metadata_url")}
            type="url"
            dir="ltr"
            disabled={busy}
            placeholder="https://idp.example.com/metadata"
          />
        </Field>
      ) : (
        <Field label={t("fields.idpMetadataXml")} hint={t("hints.metadataXml")}>
          <Textarea
            {...text("idp_metadata_xml")}
            dir="ltr"
            disabled={busy}
            rows={6}
          />
        </Field>
      )}

      <Disclosure label={t("form.more")}>
        <div className="space-y-5">
          <Field
            label={t("fields.idpSsoUrl")}
            hint={t("hints.overrideMetadata")}
          >
            <Input
              {...text("idp_sso_url")}
              type="url"
              dir="ltr"
              disabled={busy}
            />
          </Field>
          <Field
            label={t("fields.idpEntityId")}
            hint={t("hints.overrideMetadata")}
          >
            <Input {...text("idp_entity_id")} dir="ltr" disabled={busy} />
          </Field>
          <Field
            label={t("fields.idpCertificate")}
            hint={t("hints.idpCertificate")}
          >
            <Textarea
              {...text("idp_certificate")}
              dir="ltr"
              disabled={busy}
              rows={4}
              placeholder="-----BEGIN CERTIFICATE-----"
            />
          </Field>
          <Field label={t("fields.changeNote")}>
            <Input
              {...text("change_note")}
              disabled={busy}
              placeholder={t("form.changeNotePlaceholder")}
            />
          </Field>
        </div>
      </Disclosure>

      <Checkbox
        label={t("form.enableSso")}
        description={t("form.enableHint")}
        checked={draft.enabled}
        disabled={busy}
        onChange={(event) =>
          setDraft((current) => ({
            ...current,
            enabled: event.target.checked,
          }))
        }
      />
      {warning ? (
        <Notice tone="warning">{t(`accessWarning.${warning}`)}</Notice>
      ) : null}
      {failed ? (
        <Notice tone="danger">{getApiErrorMessage(failed)}</Notice>
      ) : test ? (
        <Notice tone={test.success ? "success" : "danger"}>
          <p className="font-medium">
            {t(test.success ? "connection.succeeded" : "connection.failed")}
          </p>
          <p className="text-app-ink-muted">{test.detail}</p>
        </Notice>
      ) : null}

      <div className="flex flex-wrap gap-2">
        <Button
          type="submit"
          variant="primary"
          loading={saveMutation.isPending}
          disabled={busy || !draft.domain.trim()}
        >
          {t("actions.saveConfiguration")}
        </Button>
        <Button
          onClick={() => {
            saveMutation.reset();
            testMutation.mutate();
          }}
          loading={testMutation.isPending}
          disabled={busy}
        >
          {t("actions.testConnection")}
        </Button>
        {config ? (
          <Button variant="ghost" onClick={onDone} disabled={busy}>
            {t("actions.cancel")}
          </Button>
        ) : null}
      </div>
    </form>
  );
}
