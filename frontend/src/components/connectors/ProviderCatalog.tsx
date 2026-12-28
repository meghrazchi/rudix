"use client";

import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { SourceMark } from "@/components/connectors/source-status";
import { Button } from "@/components/ui/Button";
import { SectionState } from "@/components/ui/SectionState";
import { listProviders } from "@/lib/api/connector-providers";
import { queryKeys } from "@/lib/api/query";

/** Message key of the description per provider; others get a general one. */
const DESCRIPTION_KEYS: Record<string, string> = {
  aha: "ahaDesc",
  airtable: "airtableDesc",
  amazon_s3: "amazonS3Desc",
  asana: "asanaDesc",
  azure_blob_storage: "azureBlobStorageDesc",
  azure_devops: "azureDevopsDesc",
  basecamp: "basecampDesc",
  bitbucket: "bitbucketDesc",
  box: "boxDesc",
  canva: "canvaDesc",
  clickup: "clickupDesc",
  coda: "codaDesc",
  confluence: "confluenceDesc",
  contentful: "contentfulDesc",
  discourse: "discourseDesc",
  docusign: "docusignDesc",
  dropbox: "dropboxDesc",
  dynamics_365: "dynamics365Desc",
  egnyte: "egnyteDesc",
  figma: "figmaDesc",
  freshdesk: "freshdeskDesc",
  freshservice: "freshserviceDesc",
  front: "frontDesc",
  gitbook: "gitbookDesc",
  github: "githubDesc",
  gitlab: "gitlabDesc",
  gong: "gongDesc",
  google_cloud_storage: "googleCloudStorageDesc",
  google_drive: "googleDriveDesc",
  guru: "guruDesc",
  help_scout: "helpScoutDesc",
  hubspot: "hubspotDesc",
  intercom: "intercomDesc",
  jira: "jiraDesc",
  linear: "linearDesc",
  "microsoft-sharepoint-onedrive": "sharepointDesc",
  "microsoft-teams": "teamsDesc",
  miro: "miroDesc",
  monday: "mondayDesc",
  notion: "notionDesc",
  pipedrive: "pipedriveDesc",
  productboard: "productboardDesc",
  salesforce: "salesforceDesc",
  servicenow: "servicenowDesc",
  shortcut: "shortcutDesc",
  slack: "slackDesc",
  smartsheet: "smartsheetDesc",
  stack_overflow: "stackOverflowDesc",
  trello: "trelloDesc",
  web_pages: "webPagesDesc",
  wrike: "wrikeDesc",
  zendesk: "zendeskDesc",
  zoho_crm: "zohoCrmDesc",
  zoom: "zoomDesc",
};

/** The sources this server can connect, each with a link to its setup. */
export function ProviderCatalog({
  connectedKeys,
}: {
  connectedKeys: ReadonlySet<string>;
}) {
  const t = useTranslations("connectors.page.catalog");
  const query = useQuery({
    queryKey: queryKeys.connectorProviders,
    queryFn: listProviders,
  });
  const providers = query.data?.items ?? [];

  return (
    <SectionState
      isLoading={query.isLoading}
      error={query.error}
      onRetry={() => void query.refetch()}
      isEmpty={providers.length === 0}
      emptyTitle={t("empty")}
    >
      <ul className="divide-app-border border-app-border divide-y rounded-lg border">
        {providers.map(({ key, display_name: name }) => {
          const isConnected = connectedKeys.has(key);
          const descriptionKey = DESCRIPTION_KEYS[key];
          return (
            <li key={key} className="flex items-center gap-3 px-4 py-3">
              <SourceMark name={name} />
              <div className="min-w-0 flex-1">
                <h3 className="text-app-ink text-sm font-medium">
                  {name}
                  {isConnected ? (
                    <span className="text-app-ink-subtle ms-2 font-normal">
                      {t("connected")}
                    </span>
                  ) : null}
                </h3>
                <p className="text-app-ink-muted text-sm">
                  {descriptionKey
                    ? t(descriptionKey)
                    : t("genericDesc", { name })}
                </p>
              </div>
              <Button
                size="sm"
                href={`/connectors/new/${encodeURIComponent(key)}`}
              >
                <span aria-hidden="true">
                  {t(isConnected ? "addAnother" : "connect")}
                </span>
                <span className="sr-only">
                  {t(isConnected ? "addAnotherOf" : "connectTo", { name })}
                </span>
              </Button>
            </li>
          );
        })}
      </ul>
    </SectionState>
  );
}
