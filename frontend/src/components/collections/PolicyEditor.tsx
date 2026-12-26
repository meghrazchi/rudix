"use client";

import { useEffect, useState } from "react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import {
  getCollectionPolicy,
  updateCollectionPolicy,
  type CollectionAccessGrant,
  type CollectionAccessPolicy,
} from "@/lib/api/collections";
import { getApiErrorMessage } from "@/lib/api/errors";
import { invalidateAfterMutation, queryKeys } from "@/lib/api/query";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import {
  getTeamCapabilities,
  listTeamMembers,
  type TeamMember,
  type TeamMemberListResponse,
} from "@/lib/api/team";
import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";
import { useInfiniteList } from "@/lib/pagination/useInfiniteList";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { PickerSearchInput } from "@/components/pagination/PickerSearchInput";

import { accessPolicyDescription } from "@/components/collections/collection-format";

const MEMBER_PICKER_PAGE_SIZE = 50;

type PolicyEditorProps = {
  collectionId: string;
  collectionName: string;
};

/** The values granted to one kind of grantee. */
function grantValues(
  grants: CollectionAccessGrant[] | undefined,
  type: CollectionAccessGrant["grantee_type"],
): Set<string> {
  return new Set(
    (grants ?? [])
      .filter((g) => g.grantee_type === type)
      .map((g) => g.grantee_value),
  );
}

/** The set with `value` added, or taken out when it was in it. */
function toggled(previous: Set<string>, value: string): Set<string> {
  const next = new Set(previous);
  if (!next.delete(value)) next.add(value);
  return next;
}

/** Access policy editor with role and member grants. */
export function PolicyEditor({
  collectionId,
  collectionName,
}: PolicyEditorProps) {
  const tc = useTranslations("collections.page");
  const queryClient = useQueryClient();
  const teamCapabilities = getTeamCapabilities();

  const policyQuery = useQuery({
    queryKey: queryKeys.collections.policy(collectionId),
    queryFn: () => getCollectionPolicy(collectionId),
  });

  // Server-side member search with load more instead of one 200-row page.
  const tCommon = useTranslations("common");
  const [memberSearch, setMemberSearch] = useState("");
  const memberQuery = useDebouncedValue(memberSearch.trim());
  const membersList = useInfiniteList<TeamMemberListResponse, TeamMember>({
    queryKey: queryKeys.teamMemberPicker(
      queryKeys.teamMemberPolicyPicker[2],
      memberQuery,
    ),
    pageSize: MEMBER_PICKER_PAGE_SIZE,
    enabled: teamCapabilities.listMembersEnabled,
    keepPreviousPages: true,
    fetchPage: ({ offset }) =>
      listTeamMembers({
        limit: MEMBER_PICKER_PAGE_SIZE,
        offset,
        search: memberQuery || undefined,
      }),
  });
  const membersQuery = membersList.query;

  const [policy, setPolicy] = useState<CollectionAccessPolicy | null>(null);
  const [roleGrants, setRoleGrants] = useState<Set<string>>(new Set());
  const [memberGrants, setMemberGrants] = useState<Set<string>>(new Set());
  const [isDirty, setIsDirty] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [showWarning, setShowWarning] = useState(false);

  useEffect(() => {
    if (!policyQuery.data || isDirty) return;
    const data = policyQuery.data;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setPolicy(data.access_policy);
    setRoleGrants(grantValues(data.grants, "role"));
    setMemberGrants(grantValues(data.grants, "member"));
  }, [policyQuery.data, isDirty]);

  const saveMutation = useMutation({
    mutationFn: (req: {
      access_policy: CollectionAccessPolicy;
      grants: CollectionAccessGrant[];
    }) => updateCollectionPolicy(collectionId, req),
    onSuccess: async () => {
      setSaveError(null);
      setIsDirty(false);
      setShowWarning(false);
      await invalidateAfterMutation(queryClient, "collection.policy.update");
    },
    onError: (error) => {
      setSaveError(getApiErrorMessage(error));
    },
  });

  function buildGrants(
    policy: CollectionAccessPolicy,
  ): CollectionAccessGrant[] {
    if (policy === "selected_roles")
      return Array.from(roleGrants).map((v) => ({
        grantee_type: "role" as const,
        grantee_value: v,
      }));
    if (policy === "selected_members")
      return Array.from(memberGrants).map((v) => ({
        grantee_type: "member" as const,
        grantee_value: v,
      }));
    return [];
  }

  function handlePolicyChange(next: CollectionAccessPolicy) {
    if (
      (policyQuery.data?.access_policy ?? "org_wide") === "org_wide" &&
      next !== "org_wide"
    ) {
      setShowWarning(true);
    }
    setPolicy(next);
    setIsDirty(true);
  }

  function handleDiscard() {
    setIsDirty(false);
    setShowWarning(false);
    setSaveError(null);
    // Without loaded data this restores the defaults, dropping the pending edit.
    const data = policyQuery.data;
    setPolicy(data?.access_policy ?? null);
    setRoleGrants(grantValues(data?.grants, "role"));
    setMemberGrants(grantValues(data?.grants, "member"));
  }

  if (policyQuery.isLoading)
    return <LoadingState compact title={tc("loadingPolicy")} />;
  if (policyQuery.isError) {
    if (isForbiddenError(policyQuery.error))
      return (
        <ForbiddenState
          compact
          title={tc("policyDeniedTitle")}
          description={tc("policyDeniedDesc")}
          requestId={extractRequestIdFromError(policyQuery.error)}
        />
      );
    return (
      <ErrorState
        compact
        error={policyQuery.error}
        description={getApiErrorMessage(policyQuery.error)}
        onRetry={() => void policyQuery.refetch()}
      />
    );
  }

  const effectivePolicy =
    policy ?? policyQuery.data?.access_policy ?? "org_wide";
  const members: TeamMember[] = membersList.items;
  const eligibleMembers = members.filter(
    (m) => m.role !== "owner" && m.role !== "admin" && m.user_id,
  );

  return (
    <div className="space-y-4">
      {showWarning ? (
        <p className="border-app-warning text-app-ink border-s-2 ps-3">
          {tc("restrictWarning", { name: collectionName })}
        </p>
      ) : null}

      <Field
        label={tc("policyModeLabel")}
        hint={accessPolicyDescription(effectivePolicy, tc)}
      >
        <Select
          value={effectivePolicy}
          onChange={(e) =>
            handlePolicyChange(e.target.value as CollectionAccessPolicy)
          }
        >
          <option value="org_wide">{tc("policyOptOrgWide")}</option>
          <option value="admin_only">{tc("policyOptAdminOnlyFull")}</option>
          <option value="selected_roles">
            {tc("policyLabelSelectedRoles")}
          </option>
          <option value="selected_members">
            {tc("policyLabelSelectedMembers")}
          </option>
        </Select>
      </Field>

      {effectivePolicy === "selected_roles" ? (
        <fieldset className="space-y-2">
          <legend className="text-app-ink font-medium">
            {tc("rolesWithAccess")}
          </legend>
          <p className="text-app-ink-muted">{tc("adminsAlwaysHaveAccess")}</p>
          {[
            { value: "member", label: tc("roleMember") },
            { value: "viewer", label: tc("roleViewer") },
          ].map(({ value, label }) => (
            <Checkbox
              key={value}
              label={label}
              checked={roleGrants.has(value)}
              onChange={() => {
                setRoleGrants((previous) => toggled(previous, value));
                setIsDirty(true);
              }}
            />
          ))}
          {roleGrants.size === 0 ? (
            <p className="text-app-warning">{tc("noRolesSelected")}</p>
          ) : null}
        </fieldset>
      ) : null}

      {effectivePolicy === "selected_members" ? (
        <fieldset className="space-y-2">
          <legend className="text-app-ink font-medium">
            {tc("membersWithAccess")}
          </legend>
          <p className="text-app-ink-muted">{tc("adminsAlwaysHaveAccess")}</p>
          {teamCapabilities.listMembersEnabled ? (
            <PickerSearchInput
              value={memberSearch}
              onChange={setMemberSearch}
              placeholder={tCommon("search")}
              ariaLabel={`${tCommon("search")}: ${tc("membersWithAccess")}`}
            />
          ) : null}
          {!teamCapabilities.listMembersEnabled ? (
            <p className="text-app-warning">{tc("memberPickerUnavailable")}</p>
          ) : membersQuery.isLoading ? (
            <LoadingState compact title={tc("loadingMembers")} />
          ) : eligibleMembers.length === 0 ? (
            <EmptyState
              compact
              title={tc("noEligibleMembersTitle")}
              description={tc("noEligibleMembersDesc")}
            />
          ) : (
            <ul className="divide-app-border max-h-56 divide-y overflow-auto">
              {eligibleMembers.map((m) => (
                <li key={m.user_id} className="py-2">
                  <Checkbox
                    label={m.name}
                    description={m.email}
                    checked={memberGrants.has(m.user_id!)}
                    onChange={() => {
                      setMemberGrants((previous) =>
                        toggled(previous, m.user_id!),
                      );
                      setIsDirty(true);
                    }}
                  />
                </li>
              ))}
            </ul>
          )}
          {teamCapabilities.listMembersEnabled && !membersQuery.isLoading ? (
            <LoadMoreFooter
              shown={members.length}
              total={membersList.total}
              hasMore={membersList.hasMore}
              isLoadingMore={membersList.isLoadingMore}
              onLoadMore={membersList.loadMore}
              searchHint
            />
          ) : null}
          {memberGrants.size === 0 && teamCapabilities.listMembersEnabled ? (
            <p className="text-app-warning">{tc("noMembersSelected")}</p>
          ) : null}
        </fieldset>
      ) : null}

      {!isDirty && policyQuery.data ? (
        <p className="text-app-ink-muted text-xs">
          {effectivePolicy === "org_wide" && tc("statusOrgWide")}
          {effectivePolicy === "admin_only" && tc("statusAdminOnly")}
          {effectivePolicy === "selected_roles" &&
            (() => {
              const roles = policyQuery.data.grants
                .filter((g) => g.grantee_type === "role")
                .map((g) => g.grantee_value);
              return roles.length > 0
                ? tc("statusGrantedToRoles", {
                    roles: roles
                      .map((role) =>
                        role === "viewer" ? tc("roleViewer") : tc("roleMember"),
                      )
                      .join(", "),
                  })
                : tc("statusOnlyAdmins");
            })()}
          {effectivePolicy === "selected_members" &&
            (() => {
              const count = policyQuery.data.grants.filter(
                (g) => g.grantee_type === "member",
              ).length;
              return count === 0
                ? tc("statusNoMembersGranted")
                : tc("statusMembersGranted", { count });
            })()}
        </p>
      ) : null}

      {saveError ? (
        <p role="alert" className="text-app-danger">
          {saveError}
        </p>
      ) : null}

      {isDirty ? (
        <div className="flex gap-2">
          <Button onClick={handleDiscard} disabled={saveMutation.isPending}>
            {tc("discard")}
          </Button>
          <Button
            variant="primary"
            onClick={() =>
              // Dirty implies a chosen policy, so this is the chosen one.
              saveMutation.mutate({
                access_policy: effectivePolicy,
                grants: buildGrants(effectivePolicy),
              })
            }
            disabled={saveMutation.isPending}
          >
            {saveMutation.isPending ? tc("saving") : tc("savePolicy")}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
