import { useTranslations } from "next-intl";

import { buildConnectorRootChips } from "@/components/chat/chat-connectors";
import type { ChatScopeController } from "@/components/chat/hooks/useChatScope";
import { ErrorState } from "@/components/states/ErrorState";
import { LoadingState } from "@/components/states/LoadingState";
import { getApiErrorMessage } from "@/lib/api/errors";
import { connectorProviderName } from "@/lib/connector-provider-names";

export function ScopeConnectorSection({
  scope,
}: {
  scope: ChatScopeController;
}) {
  const tc = useTranslations("chat.page");
  const {
    connectorConnectionsQuery,
    connectorConnections,
    selectedConnectorConnectionIds,
    selectedProviderSourceIds,
    toggleConnectorConnection,
    toggleProviderSource,
  } = scope;

  return (
    <div className="border-app-border bg-app-surface mb-4 rounded-lg border p-3">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div>
          <p className="text-app-ink text-xs font-semibold">
            {tc("connectorSourcesTitle")}
          </p>
          <p className="text-app-ink-muted text-xs">
            {tc("connectorSourcesSubtitle")}
          </p>
        </div>
        <span className="bg-app-accent-soft text-app-accent rounded-md px-2 py-1 text-xs font-semibold">
          {tc("numSelected", {
            n:
              selectedConnectorConnectionIds.length +
              selectedProviderSourceIds.length,
          })}
        </span>
      </div>
      {connectorConnectionsQuery.isLoading ? (
        <LoadingState compact title={tc("loadingConnectors")} />
      ) : connectorConnectionsQuery.isError ? (
        <ErrorState
          compact
          error={connectorConnectionsQuery.error}
          description={getApiErrorMessage(connectorConnectionsQuery.error)}
          onRetry={() => {
            void connectorConnectionsQuery.refetch();
          }}
        />
      ) : connectorConnections.length === 0 ? (
        <p className="text-app-ink-muted text-xs">{tc("noConnectors")}</p>
      ) : (
        <div className="space-y-2">
          {connectorConnections.map((connection) => {
            const rootChips = buildConnectorRootChips(connection);
            const connectionSelected = selectedConnectorConnectionIds.includes(
              connection.id,
            );
            return (
              <div
                key={connection.id}
                className="border-app-border bg-app-surface rounded-lg border p-3"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => toggleConnectorConnection(connection.id)}
                    className={`flex min-w-0 flex-1 items-start gap-2 text-start transition-colors ${
                      connectionSelected ? "text-app-accent" : "text-app-ink"
                    }`}
                  >
                    <span
                      className={`material-symbols-outlined mt-0.5 text-[18px] ${connectionSelected ? "text-app-accent" : "text-app-ink-muted"}`}
                      aria-hidden="true"
                    >
                      hub
                    </span>
                    <span className="min-w-0">
                      <span className="block text-sm font-semibold">
                        {connection.display_name}
                      </span>
                      <span className="text-app-ink-muted block text-xs">
                        {connectorProviderName(connection.provider_key)}
                        {connection.external_account_id
                          ? ` · ${connection.external_account_id}`
                          : ""}
                      </span>
                    </span>
                  </button>
                  <span
                    className={`rounded-md px-2 py-1 text-xs font-semibold ${
                      connectionSelected
                        ? "bg-app-accent-soft text-app-accent"
                        : "bg-app-subtle text-app-ink-muted"
                    }`}
                  >
                    {connectionSelected
                      ? tc("connectionSelected")
                      : tc("connectionSelect")}
                  </span>
                </div>
                {rootChips.length > 0 ? (
                  <div className="mt-2 flex flex-wrap gap-2">
                    {rootChips.map((root) => {
                      const selected = selectedProviderSourceIds.includes(
                        root.label,
                      );
                      return (
                        <button
                          key={root.id}
                          type="button"
                          onClick={() => {
                            if (!connectionSelected) {
                              toggleConnectorConnection(connection.id);
                            }
                            toggleProviderSource(root.label);
                          }}
                          className={`rounded-md border px-2.5 py-1 text-xs font-semibold transition-colors ${
                            selected
                              ? "border-app-accent bg-app-accent-soft text-app-accent"
                              : "border-app-border bg-app-surface text-app-ink-muted hover:border-app-border-control hover:bg-app-surface"
                          }`}
                        >
                          {root.label}
                        </button>
                      );
                    })}
                  </div>
                ) : (
                  <p className="text-app-ink-muted mt-2 text-xs">
                    {tc("useConnectionForAll")}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
