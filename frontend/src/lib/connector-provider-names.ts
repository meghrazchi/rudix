/** Product names as their makers write them; keys come from the server. */
const PROVIDER_NAMES: Readonly<Record<string, string>> = {
  aha: "Aha!",
  airtable: "Airtable",
  asana: "Asana",
  azure_blob_storage: "Azure Blob Storage",
  azure_devops: "Azure DevOps",
  amazon_s3: "Amazon S3",
  basecamp: "Basecamp",
  bitbucket: "Bitbucket",
  box: "Box",
  canva: "Canva",
  clickup: "ClickUp",
  coda: "Coda",
  confluence: "Confluence",
  contentful: "Contentful",
  discourse: "Discourse",
  docusign: "DocuSign",
  dropbox: "Dropbox",
  dynamics_365: "Microsoft Dynamics 365",
  egnyte: "Egnyte",
  figma: "Figma",
  freshdesk: "Freshdesk",
  freshservice: "Freshservice",
  front: "Front",
  gitbook: "GitBook",
  github: "GitHub",
  google_cloud_storage: "Google Cloud Storage",
  gitlab: "GitLab",
  gong: "Gong",
  google_drive: "Google Drive",
  guru: "Guru",
  help_scout: "Help Scout",
  hubspot: "HubSpot",
  intercom: "Intercom",
  jira: "Jira",
  linear: "Linear",
  "microsoft-sharepoint-onedrive": "SharePoint / OneDrive",
  "microsoft-teams": "Microsoft Teams",
  miro: "Miro",
  monday: "monday.com",
  notion: "Notion",
  pipedrive: "Pipedrive",
  productboard: "Productboard",
  salesforce: "Salesforce",
  servicenow: "ServiceNow",
  shortcut: "Shortcut",
  slack: "Slack",
  trello: "Trello",
  smartsheet: "Smartsheet",
  web_pages: "Web pages",
  wrike: "Wrike",
  stack_overflow: "Stack Overflow Internal",
  zendesk: "Zendesk",
  zoho_crm: "Zoho CRM",
  zoom: "Zoom",
};

/** The name to show for a provider key, readable even for an unknown one. */
export function connectorProviderName(providerKey: string): string {
  return (
    PROVIDER_NAMES[providerKey] ??
    providerKey
      .replace(/[_-]+/g, " ")
      .replace(/\b\w/g, (char) => char.toUpperCase())
  );
}
