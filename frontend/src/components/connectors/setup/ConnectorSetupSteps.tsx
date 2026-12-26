"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import {
  configSummary,
  externalAccountPlaceholder,
  fieldLabel,
  fieldPlaceholder,
  validateConfigField,
} from "@/components/connectors/setup/configHelpers";
import type { ConnectorSetupState } from "@/components/connectors/setup/types";
import type { WizardStepProps } from "@/components/connectors/wizard/types";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Textarea } from "@/components/ui/Input";
import type {
  ProviderConfigSchemaField,
  ProviderSummary,
} from "@/lib/api/connector-providers";

type StepProps = WizardStepProps<ConnectorSetupState> & {
  provider: ProviderSummary;
};

/** Texts of a provider's own fields: translated, or from its schema. */
function useFieldTexts(provider: ProviderSummary) {
  const t = useTranslations("connectors.setup");
  return (name: string, field: ProviderConfigSchemaField) => {
    const text = (part: string, fallback: string | undefined) => {
      const key = `fields.${provider.key}.${name}.${part}`;
      return t.has(key) ? t(key) : fallback;
    };
    return {
      label: text("label", undefined) ?? fieldLabel(name, field),
      description: text("description", field.description ?? undefined),
      placeholder: text("placeholder", fieldPlaceholder(name, field)),
    };
  };
}

/** Name of the connection, and the account when there are several. */
export function BasicStep({ state, onChange, provider }: StepProps) {
  const t = useTranslations("connectors.setup.basics");
  const isMicrosoft = provider.key === "microsoft-sharepoint-onedrive";
  return (
    <div className="space-y-5">
      <Field required label={t("connectionName")}>
        <Input
          value={state.display_name}
          onChange={(event) => onChange({ display_name: event.target.value })}
          placeholder={t("namePlaceholder", {
            provider: provider.display_name,
          })}
        />
      </Field>
      <Field
        label={t(isMicrosoft ? "tenantAccountId" : "externalAccountId")}
        hint={t(isMicrosoft ? "tenantHelper" : "accountHelper")}
      >
        <Input
          value={state.external_account_id}
          onChange={(event) =>
            onChange({ external_account_id: event.target.value })
          }
          placeholder={externalAccountPlaceholder(provider.key)}
        />
      </Field>
    </div>
  );
}

/** What to sync: one control per field of the provider's schema. */
export function ScopeStep({ state, onChange, provider }: StepProps) {
  const t = useTranslations("connectors.setup");
  const textsOf = useFieldTexts(provider);
  const [touched, setTouched] = useState<ReadonlySet<string>>(new Set());
  const fields = Object.entries(provider.config_schema.properties ?? {});
  const required = provider.config_schema.required ?? [];

  if (fields.length === 0) {
    return <p className="text-app-ink-muted text-sm">{t("scope.noFields")}</p>;
  }

  return (
    <div className="space-y-5">
      {fields.map(([name, field]) => {
        const { label, description, placeholder } = textsOf(name, field);
        const value = state.config_values[name] ?? "";
        const setValue = (next: string | boolean) =>
          onChange({ config_values: { ...state.config_values, [name]: next } });
        if (field.type === "boolean") {
          return (
            <Checkbox
              key={name}
              label={label}
              description={description}
              checked={Boolean(value)}
              onChange={(event) => setValue(event.target.checked)}
            />
          );
        }
        const problem = validateConfigField(
          name,
          field,
          value,
          required.includes(name),
        );
        const isList = field.type === "array";
        const isQuery = name === "jql_filter" || name === "cql_filter";
        const control = {
          value: String(value),
          placeholder,
          onBlur: () => setTouched((names) => new Set(names).add(name)),
        };
        return (
          <Field
            key={name}
            label={label}
            hint={description}
            required={required.includes(name)}
            error={
              problem && touched.has(name) ? t(`validation.${problem}`) : null
            }
          >
            {isList || isQuery ? (
              <Textarea
                {...control}
                rows={isQuery ? 4 : 2}
                onChange={(event) => setValue(event.target.value)}
              />
            ) : (
              <Input
                {...control}
                onChange={(event) => setValue(event.target.value)}
              />
            )}
          </Field>
        );
      })}
    </div>
  );
}

/** Everything that was chosen, and what happens after the last button. */
export function ReviewStep({ state, provider }: StepProps) {
  const t = useTranslations("connectors.setup");
  const textsOf = useFieldTexts(provider);
  const scope = configSummary(
    provider,
    state.config_values,
    t("common.enabled"),
    t("scope.aclSummary"),
    (name, field) => textsOf(name, field).label,
  );
  const next =
    provider.capabilities.auth_type === "oauth2" ? "oauthNext" : "directNext";
  return (
    <dl className="space-y-4 text-sm">
      <div>
        <dt className="text-app-ink-subtle">{t("basics.connectionName")}</dt>
        <dd className="text-app-ink mt-0.5">
          <bdi>{state.display_name}</bdi>
        </dd>
      </div>
      <div>
        <dt className="text-app-ink-subtle">{t("review.sourceScope")}</dt>
        {scope.length === 0 ? (
          <dd className="text-app-ink mt-0.5">{t("review.noFilter")}</dd>
        ) : (
          scope.map((item) => (
            <dd key={item} className="text-app-ink mt-0.5 break-words">
              <bdi>{item}</bdi>
            </dd>
          ))
        )}
      </div>
      <div>
        <dt className="text-app-ink-subtle">{t("review.nextTitle")}</dt>
        <dd className="text-app-ink mt-0.5">{t(`review.${next}`)}</dd>
      </div>
    </dl>
  );
}
