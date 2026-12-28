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
    description: "Read pages",
  },
  {
    scope: "search:confluence",
    required: false,
    description: "Search for pages and changes",
  },
  {
    scope: "read:space:confluence",
    required: false,
    description: "List spaces by name",
  },
  {
    scope: "read:space.permission:confluence",
    required: false,
    description: "Read who can open a space",
  },
  {
    scope: "read:content.metadata:confluence",
    required: false,
    description: "Read which pages and folders are above a page",
  },
  {
    scope: "read:folder:confluence",
    required: false,
    description: "Read who can open a folder",
  },
  {
    scope: "read:confluence-groups",
    required: false,
    description: "Read the members of groups",
  },
  {
    scope: "read:user:confluence",
    required: false,
    description: "Read which accounts are active",
  },
  {
    scope: "read:confluence-user",
    required: false,
    description: "Read which account signed in",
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
