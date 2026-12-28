export type OAuthScope = {
  scope: string;
  required: boolean;
  description: string;
};

/** All the sign-in asks for: a scope the app does not have can stop it. */
export const CONFLUENCE_SCOPES: OAuthScope[] = [
  {
    scope: "read:confluence-content.all",
    required: true,
    description: "Read pages, blog posts, and attachments",
  },
  {
    scope: "read:confluence-space.summary",
    required: false,
    description: "List accessible spaces",
  },
  {
    scope: "read:confluence-content.summary",
    required: false,
    description: "Read summaries of pages and blog posts",
  },
  {
    scope: "read:confluence-user",
    required: false,
    description: "Read the names of authors",
  },
  {
    scope: "search:confluence",
    required: false,
    description: "Search for pages and changes",
  },
  {
    scope: "readonly:content.attachment:confluence",
    required: false,
    description: "Download attachments",
  },
  {
    scope: "offline_access",
    required: false,
    description: "Refresh access tokens without re-authentication",
  },
];

export const GOOGLE_DRIVE_SCOPES: OAuthScope[] = [
  {
    scope: "https://www.googleapis.com/auth/drive.readonly",
    required: true,
    description: "Read files, folders, and their sharing",
  },
  {
    scope:
      "https://www.googleapis.com/auth/admin.directory.group.member.readonly",
    required: false,
    description: "Read the members of Google groups",
  },
  {
    scope: "https://www.googleapis.com/auth/admin.directory.user.readonly",
    required: false,
    description: "Read the people of your domain",
  },
];

export const MICROSOFT_SHAREPOINT_ONEDRIVE_SCOPES: OAuthScope[] = [
  {
    scope: "offline_access",
    required: true,
    description: "Refresh access without reauthorizing the app",
  },
  {
    scope: "Files.Read.All",
    required: true,
    description: "Read OneDrive files and document library content",
  },
  {
    scope: "Sites.Read.All",
    required: true,
    description: "Discover SharePoint sites and libraries",
  },
  {
    scope: "User.Read",
    required: false,
    description: "Name the signed-in account and your organization",
  },
  {
    scope: "User.ReadBasic.All",
    required: false,
    description: "Match people by their verified address",
  },
  {
    scope: "GroupMember.ReadBasic.All",
    required: false,
    description: "Read who is in a group (administrator consent)",
  },
];
