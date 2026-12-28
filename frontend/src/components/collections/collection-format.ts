import type { useTranslations } from "next-intl";

import type { CollectionAccessPolicy } from "@/lib/api/collections";
import type { AppRole } from "@/lib/auth-session";

const COLLECTIONS_PAGE_SIZE = 20;
const COLLECTION_DOCS_INITIAL_LIMIT = 10;
const COLLECTION_PICKER_PAGE_SIZE = 10;

type CollectionCapabilities = {
  canCreate: boolean;
  canEdit: boolean;
  canDelete: boolean;
  canManageDocuments: boolean;
  canManagePolicy: boolean;
};

function resolveCollectionCapabilities(
  role: AppRole | undefined,
): CollectionCapabilities {
  const isAdminLike = role === "owner" || role === "admin";
  const isMember = role === "member";
  // developer holds collections:create but not collections:manage/delete.
  const isDeveloper = role === "developer";
  return {
    canCreate: isAdminLike || isMember || isDeveloper,
    canEdit: isAdminLike || isMember,
    canDelete: isAdminLike,
    canManageDocuments: isAdminLike || isMember,
    canManagePolicy: isAdminLike,
  };
}

function accessPolicyLabel(
  policy: CollectionAccessPolicy,
  tc: ReturnType<typeof useTranslations>,
): string {
  switch (policy) {
    case "org_wide":
      return tc("policyLabelOrgWide");
    case "admin_only":
      return tc("policyLabelAdminOnly");
    case "selected_roles":
      return tc("policyLabelSelectedRoles");
    case "selected_members":
      return tc("policyLabelSelectedMembers");
    default:
      return policy;
  }
}

function accessPolicyDescription(
  policy: CollectionAccessPolicy,
  tc: ReturnType<typeof useTranslations>,
): string {
  switch (policy) {
    case "org_wide":
      return tc("policyDescOrgWide");
    case "admin_only":
      return tc("policyDescAdminOnly");
    case "selected_roles":
      return tc("policyDescSelectedRoles");
    case "selected_members":
      return tc("policyDescSelectedMembers");
    default:
      return "";
  }
}

export {
  COLLECTIONS_PAGE_SIZE,
  COLLECTION_DOCS_INITIAL_LIMIT,
  COLLECTION_PICKER_PAGE_SIZE,
  accessPolicyDescription,
  accessPolicyLabel,
  resolveCollectionCapabilities,
};
export type { CollectionCapabilities };
