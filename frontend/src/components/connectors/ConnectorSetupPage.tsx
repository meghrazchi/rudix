"use client";

import { useMemo, useState } from "react";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { ProviderCapabilities } from "@/components/connectors/setup/ProviderCapabilities";
import {
  buildConfigFieldState,
  buildProviderConfig,
  validateConfigField,
} from "@/components/connectors/setup/configHelpers";
import { ConfluenceSetupGuide } from "@/components/connectors/setup/ConfluenceSetupGuide";
import {
  BasicStep,
  ReviewStep,
  ScopeStep,
} from "@/components/connectors/setup/ConnectorSetupSteps";
import { GoogleDriveSetupGuide } from "@/components/connectors/setup/GoogleDriveSetupGuide";
import { MicrosoftSharePointOneDriveSetupGuide } from "@/components/connectors/setup/MicrosoftSetupGuide";
import { NotionSetupGuide } from "@/components/connectors/setup/NotionSetupGuide";
import { PermissionReviewStep } from "@/components/connectors/setup/PermissionReviewStep";
import type { ConnectorSetupState } from "@/components/connectors/setup/types";
import { ConnectorWizard } from "@/components/connectors/wizard/ConnectorWizard";
import type { ConnectorWizardConfig } from "@/components/connectors/wizard/types";
import { PageContainer } from "@/components/templates/PageContainer";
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

const GUIDES: Record<string, () => React.JSX.Element> = {
  confluence: ConfluenceSetupGuide,
  google_drive: GoogleDriveSetupGuide,
  "microsoft-sharepoint-onedrive": MicrosoftSharePointOneDriveSetupGuide,
  notion: NotionSetupGuide,
};

/** The fields of the provider's schema are filled in as required. */
function scopeIsValid(provider: ProviderSummary, state: ConnectorSetupState) {
  const { properties = {}, required = [] } = provider.config_schema;
  return Object.entries(properties).every(
    ([name, field]) =>
      !validateConfigField(
        name,
        field,
        state.config_values[name] ?? "",
        required.includes(name),
      ),
  );
}

type Steps = ConnectorWizardConfig<ConnectorSetupState>["steps"];

function SetupWizard({ provider }: { provider: ProviderSummary }) {
  const t = useTranslations("connectors.setup.steps");
  const router = useRouter();
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const initialState = useMemo<ConnectorSetupState>(
    () => ({
      display_name: provider.display_name,
      external_account_id: "",
      config_values: buildConfigFieldState(provider.config_schema),
      confirmed: false,
    }),
    [provider],
  );

  // Stable components: a new function per render would remount the step, and
  // a field would lose its focus.
  const steps = useMemo<Steps>(
    () => [
      {
        key: "basics",
        label: t("basics"),
        component: function Basics(props) {
          return <BasicStep {...props} provider={provider} />;
        },
        canProceed: (state) => state.display_name.trim().length > 0,
      },
      {
        key: "scope",
        label: t("scope"),
        component: function Scope(props) {
          return <ScopeStep {...props} provider={provider} />;
        },
        canProceed: (state) => scopeIsValid(provider, state),
      },
      {
        key: "permissions",
        label: t("permissions"),
        component: function Permissions(props) {
          return <PermissionReviewStep {...props} provider={provider} />;
        },
        canProceed: (state) => state.confirmed,
      },
      {
        key: "review",
        label: t("review"),
        component: function Review(props) {
          return <ReviewStep {...props} provider={provider} />;
        },
      },
    ],
    [provider, t],
  );

  async function handleComplete(state: ConnectorSetupState): Promise<void> {
    setErrorMessage(null);
    const connection = {
      provider_key: provider.key,
      display_name: state.display_name.trim(),
      external_account_id: state.external_account_id.trim() || null,
      config: buildProviderConfig(provider.config_schema, state.config_values),
    };
    try {
      if (provider.capabilities.auth_type === "oauth2") {
        const apiUrl = getFrontendRuntimeConfig().apiUrl.replace(/\/$/, "");
        const result = await beginConnectorOAuthConnect({
          ...connection,
          redirect_uri: `${apiUrl}/connectors/oauth/callback`,
        });
        window.location.assign(result.authorization_url);
        return;
      }
      const created = await createConnectorConnection(connection);
      router.push(`/connectors/${created.id}`);
    } catch (error) {
      setErrorMessage(getApiErrorMessage(error));
    }
  }

  return (
    <div>
      <ConnectorWizard
        config={{
          providerKey: provider.key,
          displayName: provider.display_name,
          initialState,
          steps,
          onComplete: handleComplete,
          onCancel: () => router.push(SOURCES_PATH),
        }}
      />
      {errorMessage ? (
        <p role="alert" className="text-app-danger mt-3 text-end text-sm">
          {errorMessage}
        </p>
      ) : null}
    </div>
  );
}

function ProviderSetup({ providerKey }: { providerKey: string }) {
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

  const { auth_type: authType, notes } = provider.capabilities;
  const descriptionKey = `providers.${provider.key}.description`;
  const Guide = GUIDES[provider.key];
  return (
    <PageContainer width="narrow">
      <PageHeader
        title={t("connectTitle", { provider: provider.display_name })}
        description={
          t.has(descriptionKey)
            ? t(descriptionKey)
            : (notes ?? t("providerDescriptionFallback"))
        }
        back={back}
      />
      <dl className="mb-6 space-y-3 text-sm">
        <div>
          <dt className="text-app-ink-subtle">{t("authType")}</dt>
          <dd className="text-app-ink mt-0.5">{t(`authTypes.${authType}`)}</dd>
        </div>
        <ProviderCapabilities provider={provider} />
      </dl>
      {Guide ? <Guide /> : null}
      <div className="mt-8">
        <SetupWizard provider={provider} />
      </div>
    </PageContainer>
  );
}

export function ConnectorSetupPage({ providerKey }: { providerKey: string }) {
  const client = useMemo(
    () => new QueryClient({ defaultOptions: { queries: { retry: false } } }),
    [],
  );
  return (
    <QueryClientProvider client={client}>
      <ProviderSetup providerKey={providerKey} />
    </QueryClientProvider>
  );
}
