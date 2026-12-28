"use client";

import { useState, type FormEvent } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { AppSetupGuide } from "@/components/connectors/setup/AppSetupGuide";
import { ConfluenceSetupGuide } from "@/components/connectors/setup/ConfluenceSetupGuide";
import { validateConfigField } from "@/components/connectors/setup/configHelpers";
import { GoogleDriveSetupGuide } from "@/components/connectors/setup/GoogleDriveSetupGuide";
import { MicrosoftSharePointOneDriveSetupGuide } from "@/components/connectors/setup/MicrosoftSetupGuide";
import { KeySignInForm } from "@/components/connectors/setup/KeySignInForm";
import { NotionSetupGuide } from "@/components/connectors/setup/NotionSetupGuide";
import {
  GOOGLE_DRIVE_SCOPES,
  MICROSOFT_SHAREPOINT_ONEDRIVE_SCOPES,
  type OAuthScope,
} from "@/components/connectors/setup/oauthScopes";
import { SettingField } from "@/components/connectors/setup/SettingField";
import { useIsConnected } from "@/components/connectors/setup/use-is-connected";
import { StatusText } from "@/components/documents/StatusText";
import { PageContainer } from "@/components/templates/PageContainer";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { SectionState } from "@/components/ui/SectionState";
import {
  getProvider,
  type ProviderSummary,
} from "@/lib/api/connector-providers";
import {
  beginConnectorOAuthConnect,
  createConnectorConnection,
} from "@/lib/api/connectors";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import { getFrontendRuntimeConfig } from "@/lib/runtime-config";

const SOURCES_PATH = "/admin/sources/connectors";

type Guide = (props: { defaultOpen?: boolean }) => React.JSX.Element;

/** Sources with their own wording; all others share one guide. */
const GUIDES: Record<string, Guide> = {
  confluence: ConfluenceSetupGuide,
  google_drive: GoogleDriveSetupGuide,
  "microsoft-sharepoint-onedrive": MicrosoftSharePointOneDriveSetupGuide,
  notion: NotionSetupGuide,
};

/**
 * Sources whose groups need an administrator: asked for only on request, so that anybody
 * can sign in without.
 */
const GROUP_OPTIONS: Partial<
  Record<
    string,
    { text: "googleGroups" | "microsoftGroups"; scopes: OAuthScope[] }
  >
> = {
  google_drive: { text: "googleGroups", scopes: GOOGLE_DRIVE_SCOPES },
  "microsoft-sharepoint-onedrive": {
    text: "microsoftGroups",
    scopes: MICROSOFT_SHAREPOINT_ONEDRIVE_SCOPES,
  },
};

/**
 * One button: sign in. An address is asked only when the sign-in needs it, a
 * name only when the same source is connected already.
 */
function ConnectForm({ provider }: { provider: ProviderSummary }) {
  const t = useTranslations("connectors.setup");
  const router = useRouter();
  const [name, setName] = useState(provider.display_name);
  const [address, setAddress] = useState<Record<string, string>>({});
  const isAnother = useIsConnected(provider.key);
  const groupOption = GROUP_OPTIONS[provider.key];
  const [withGroups, setWithGroups] = useState(false);
  const fields = (provider.connect_fields ?? []).map((field) => {
    const definition = provider.config_schema.properties[field];
    const value = address[field] ?? String(definition.default ?? "");
    return { name: field, definition, value };
  });
  const isValid =
    name.trim().length > 0 &&
    fields.every(
      (field) =>
        !validateConfigField(field.name, field.definition, field.value, true),
    );

  const connect = useMutation({
    mutationFn: async () => {
      const connection = {
        provider_key: provider.key,
        display_name: name.trim(),
        external_account_id: null,
        config: Object.fromEntries(
          fields.map((field) => [field.name, field.value.trim()]),
        ),
      };
      if (provider.capabilities.auth_type !== "oauth2") {
        const created = await createConnectorConnection(connection);
        router.push(`/connectors/${created.id}`);
        return;
      }
      const apiUrl = getFrontendRuntimeConfig().apiUrl.replace(/\/$/, "");
      const { authorization_url: url } = await beginConnectorOAuthConnect({
        ...connection,
        redirect_uri: `${apiUrl}/connectors/oauth/callback`,
        ...(groupOption && withGroups
          ? { requested_scopes: groupOption.scopes.map(({ scope }) => scope) }
          : {}),
      });
      window.location.assign(url);
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    connect.mutate();
  }

  return (
    <form onSubmit={submit} className="space-y-5">
      {isAnother ? (
        <Field
          required
          label={t("basics.connectionName")}
          hint={t("connect.nameHint")}
        >
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
      ) : null}
      {fields.map((field) => (
        <SettingField
          key={field.name}
          providerKey={provider.key}
          name={field.name}
          definition={field.definition}
          required
          value={field.value}
          onChange={(value) =>
            setAddress((current) => ({
              ...current,
              [field.name]: String(value),
            }))
          }
        />
      ))}
      {groupOption ? (
        <Checkbox
          label={t(`connect.${groupOption.text}`)}
          description={t(`connect.${groupOption.text}Hint`)}
          checked={withGroups}
          onChange={(event) => setWithGroups(event.target.checked)}
        />
      ) : null}
      {connect.error ? (
        <p role="alert" className="text-app-danger text-sm">
          {getApiErrorMessage(connect.error)}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button
          type="submit"
          variant="primary"
          disabled={!isValid || !provider.is_prepared}
          // Stays busy after success: the browser is leaving the page.
          loading={connect.isPending || connect.isSuccess}
        >
          {t("connect.signIn", { provider: provider.display_name })}
        </Button>
        <Button href={SOURCES_PATH}>{t("wizard.cancel")}</Button>
      </div>
      <p className="text-app-ink-muted text-sm">{t("connect.next")}</p>
    </form>
  );
}

export function ConnectorSetupPage({
  providerKey,
  connectionId,
}: {
  providerKey: string;
  /** Set to give an existing connection a new key. */
  connectionId?: string;
}) {
  const t = useTranslations("connectors.setup");
  const query = useQuery({
    queryKey: queryKeys.connectorProvider(providerKey),
    queryFn: () => getProvider(providerKey),
  });
  const back = { href: SOURCES_PATH, label: t("backToConnectors") };
  const provider = query.data;

  if (!provider) {
    return (
      <PageContainer width="narrow">
        <PageHeader
          title={t(query.isLoading ? "loading" : "loadErrorTitle")}
          back={back}
        />
        <SectionState
          isLoading={query.isLoading}
          error={query.error}
          onRetry={() => void query.refetch()}
          isEmpty
          emptyTitle={t("loadErrorDescription")}
        >
          {null}
        </SectionState>
      </PageContainer>
    );
  }

  if (provider.sign_in && connectionId) {
    const href = `/connectors/${encodeURIComponent(connectionId)}`;
    return (
      <PageContainer width="narrow">
        <PageHeader
          title={t("key.reconnectTitle", { provider: provider.display_name })}
          description={t("key.reconnectDescription")}
          back={{ href, label: t("key.reconnectBack") }}
        />
        <KeySignInForm
          provider={provider}
          signIn={provider.sign_in}
          connectionId={connectionId}
          cancelHref={href}
        />
      </PageContainer>
    );
  }

  const descriptionKey = `providers.${provider.key}.description`;
  const Guide = GUIDES[provider.key];
  const isUnprepared = !provider.is_prepared;
  return (
    <PageContainer width="narrow">
      <PageHeader
        title={t("connectTitle", { provider: provider.display_name })}
        description={
          t.has(descriptionKey)
            ? t(descriptionKey)
            : t("providerDescriptionFallback")
        }
        back={back}
      />
      <div className="space-y-8">
        {isUnprepared ? (
          <div className="text-sm">
            <StatusText tone="warning" label={t("connect.unpreparedTitle")} />
            <p className="text-app-ink-muted mt-0.5">
              {t("connect.unprepared", { provider: provider.display_name })}
            </p>
          </div>
        ) : null}
        {provider.sign_in ? (
          <KeySignInForm
            provider={provider}
            signIn={provider.sign_in}
            cancelHref={SOURCES_PATH}
          />
        ) : (
          <ConnectForm provider={provider} />
        )}
        {!provider.has_oauth ? null : Guide ? (
          <Guide defaultOpen={isUnprepared} />
        ) : (
          <AppSetupGuide provider={provider} defaultOpen={isUnprepared} />
        )}
      </div>
    </PageContainer>
  );
}
