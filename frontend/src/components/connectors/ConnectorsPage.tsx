"use client";

import { useRef } from "react";
import { Plus } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ConnectionsTable } from "@/components/connectors/ConnectionsTable";
import { ProviderCatalog } from "@/components/connectors/ProviderCatalog";
import { sourceStatus } from "@/components/connectors/source-status";
import { useDeleteConnection } from "@/components/connectors/use-delete-connection";
import { StatusText } from "@/components/documents/StatusText";
import { ContextualHelpLink } from "@/components/help/ContextualHelpLink";
import { ListTemplate } from "@/components/templates/ListTemplate";
import { Button } from "@/components/ui/Button";
import { SectionState } from "@/components/ui/SectionState";
import { listConnectorConnections } from "@/lib/api/connectors";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

/** Admin list of the connected sources, with the catalog to add one. */
export function ConnectorsPage() {
  const t = useTranslations("connectors.page");
  const tNav = useTranslations("nav");
  const catalogRef = useRef<HTMLElement>(null);
  const connectionsQuery = useQuery({
    queryKey: queryKeys.connectorConnections,
    queryFn: listConnectorConnections,
  });

  const deletion = useDeleteConnection();

  const connections = connectionsQuery.data?.items ?? [];
  const attention = connections.filter(
    (connection) => sourceStatus(connection) === "attention",
  ).length;

  return (
    <ListTemplate
      title={tNav("items.manageConnectors.label")}
      description={tNav("items.manageConnectors.description")}
      status={<ContextualHelpLink topic="manage-connectors" />}
      actions={
        <Button
          variant="primary"
          icon={<Plus aria-hidden="true" className="h-4 w-4" />}
          onClick={() =>
            catalogRef.current?.scrollIntoView({ behavior: "smooth" })
          }
        >
          {tNav("shell.sources.add")}
        </Button>
      }
      summary={
        attention > 0 ? (
          <StatusText
            tone="warning"
            label={t("attention", { count: attention })}
          />
        ) : null
      }
    >
      {deletion.error ? (
        <p role="alert" className="text-app-danger text-sm">
          {getApiErrorMessage(deletion.error)}
        </p>
      ) : null}
      <SectionState
        isLoading={connectionsQuery.isLoading}
        error={connectionsQuery.error}
        onRetry={() => void connectionsQuery.refetch()}
        isEmpty={connections.length === 0}
        emptyTitle={t("table.noSourcesYet")}
        emptyDescription={t("table.optionalDescription")}
        emptyAction={
          <Button href="/documents">{t("table.optionalAction")}</Button>
        }
      >
        <ConnectionsTable
          connections={connections}
          isDeleting={deletion.isPending}
          onDelete={deletion.mutate}
        />
      </SectionState>

      <section
        id="catalog"
        ref={catalogRef}
        aria-labelledby="catalog-title"
        className="scroll-mt-6 pt-4"
      >
        <h2
          id="catalog-title"
          className="text-app-ink text-base leading-6 font-semibold"
        >
          {t("catalog.sectionTitle")}
        </h2>
        <p className="text-app-ink-muted mt-1 mb-3 text-sm">
          {t("catalog.sectionDescription")}
        </p>
        <ProviderCatalog
          connectedKeys={
            new Set(connections.map((connection) => connection.provider_key))
          }
        />
      </section>
    </ListTemplate>
  );
}
