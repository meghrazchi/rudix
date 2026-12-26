"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ScopeFields } from "@/components/admin/developers/scopes";
import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  createServiceAccount,
  updateServiceAccount,
  VALID_ENVIRONMENTS,
  VALID_SCOPES,
  type ServiceAccount,
} from "@/lib/api/service-accounts";

/** Creates an account, or changes the details of the given one. */
export function AccountForm({
  account,
  onClose,
  onSaved,
}: {
  account: ServiceAccount | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("adminServiceAccounts");
  const [name, setName] = useState(account?.name ?? "");
  const [description, setDescription] = useState(account?.description ?? "");
  const [environment, setEnvironment] = useState<ServiceAccount["environment"]>(
    account?.environment ?? "production",
  );
  const [scopes, setScopes] = useState<ReadonlySet<string>>(new Set());

  const saveMutation = useMutation({
    mutationFn: () => {
      const details = {
        name: name.trim(),
        description: description.trim() || null,
        environment,
      };
      return account
        ? updateServiceAccount(account.id, details)
        : createServiceAccount({ ...details, scopes: Array.from(scopes) });
    },
    onSuccess: onSaved,
  });

  return (
    <FormDrawer
      title={account ? t("form.editTitle") : t("form.createTitle")}
      submitLabel={account ? t("form.save") : t("create")}
      canSubmit={Boolean(name.trim())}
      pending={saveMutation.isPending}
      error={
        saveMutation.isError ? getApiErrorMessage(saveMutation.error) : null
      }
      onSubmit={() => saveMutation.mutate()}
      onClose={onClose}
    >
      <Field label={t("name")} required>
        <Input
          data-overlay-autofocus="true"
          value={name}
          onChange={(event) => setName(event.target.value)}
          maxLength={256}
          placeholder={t("form.namePlaceholder")}
        />
      </Field>
      <Field label={t("form.description")}>
        <Textarea
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          rows={2}
          maxLength={1024}
        />
      </Field>
      <Field label={t("environment")} hint={t("form.environmentHint")}>
        <Select
          value={environment}
          onChange={(event) =>
            setEnvironment(event.target.value as ServiceAccount["environment"])
          }
        >
          {VALID_ENVIRONMENTS.map((value) => (
            <option key={value} value={value}>
              {t(`environments.${value}`)}
            </option>
          ))}
        </Select>
      </Field>
      {account ? null : (
        <ScopeFields
          legend={t("scopes")}
          hint={t("form.scopesHint")}
          scopes={VALID_SCOPES}
          selected={scopes}
          onChange={setScopes}
        />
      )}
    </FormDrawer>
  );
}
