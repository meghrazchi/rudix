"use client";

import type { ReactNode } from "react";
import dynamic from "next/dynamic";
import { RefreshCw } from "lucide-react";
import { useTranslations } from "next-intl";

import {
  accessPolicyDescription,
  accessPolicyLabel,
  type CollectionCapabilities,
} from "@/components/collections/collection-format";
import { PolicyEditor } from "@/components/collections/PolicyEditor";
import type { CollectionDrawerController } from "@/components/collections/useCollectionDetailDrawer";
import { RelativeDate } from "@/components/documents/RelativeDate";
import { Button } from "@/components/ui/Button";
import type { CollectionDetailResponse } from "@/lib/api/collections";
import { useEffectivePermissions } from "@/lib/use-permissions";

// Only for people who see AI Protect (1.9.0, R19-10).
const CollectionScopeLabels = dynamic(
  () => import("@/components/protect/CollectionScopeLabels"),
);

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-app-ink-subtle">{label}</dt>
      <dd className="text-app-ink mt-0.5 break-words">{children}</dd>
    </div>
  );
}

/** Rules of a collection that fills itself, with a refresh for editors. */
function MembershipRules({
  ctl,
  detail,
  canRefresh,
}: {
  ctl: CollectionDrawerController;
  detail: CollectionDetailResponse;
  canRefresh: boolean;
}) {
  const { tc, refreshRulesMutation } = ctl;
  const tr = useTranslations("collections.rules");
  const rules = detail.rule_schema;
  const valueLabel = (value: string) =>
    tr.has(`values.${value}` as never) ? tr(`values.${value}` as never) : value;
  return (
    <section>
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-app-ink text-base font-semibold">
          {tc("membershipRules")}
        </h3>
        {canRefresh ? (
          <Button
            size="sm"
            icon={<RefreshCw aria-hidden="true" className="h-4 w-4" />}
            disabled={refreshRulesMutation.isPending}
            onClick={() => refreshRulesMutation.mutate()}
          >
            {refreshRulesMutation.isPending
              ? tc("refreshing")
              : tc("refreshNow")}
          </Button>
        ) : null}
      </div>
      {rules ? (
        <>
          <p className="text-app-ink-muted mt-1">
            {rules.logic === "and" ? tc("rulesMatchAll") : tc("rulesMatchAny")}
          </p>
          <ul className="mt-2 space-y-1">
            {rules.conditions.map((condition, index) => (
              <li key={index} className="flex flex-wrap gap-x-1.5">
                <span className="text-app-ink font-medium">
                  {tr(`fields.${condition.field}`)}
                </span>
                <span className="text-app-ink-muted">
                  {tr(`operators.${condition.operator}`)}
                </span>
                <span className="text-app-ink">
                  {[condition.value].flat().map(valueLabel).join(", ")}
                </span>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="text-app-ink-muted mt-1">{tc("noRules")}</p>
      )}
      {detail.last_rule_evaluated_at ? (
        <p className="text-app-ink-muted mt-2 text-xs">
          {tc("lastChecked")}{" "}
          <RelativeDate value={detail.last_rule_evaluated_at} />
        </p>
      ) : null}
    </section>
  );
}

/** Facts, rules and access of the opened collection. */
export function CollectionDrawerOverview({
  ctl,
  detail,
  capabilities,
}: {
  ctl: CollectionDrawerController;
  detail: CollectionDetailResponse;
  capabilities: CollectionCapabilities;
}) {
  const { hasPermission } = useEffectivePermissions();
  const { tc, collectionId } = ctl;
  const { document_count: total, indexed_count: indexed } = detail;
  return (
    <>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3">
        <Fact label={tc("tableDocuments")}>
          {indexed < total
            ? tc("docsIndexedOf", { indexed, total })
            : total.toLocaleString()}
        </Fact>
        <Fact label={tc("ownerLabel")}>{detail.owner_email ?? "-"}</Fact>
        <Fact label={tc("tableUpdated")}>
          <RelativeDate value={detail.updated_at} />
        </Fact>
      </dl>
      {detail.is_dynamic ? (
        <MembershipRules
          ctl={ctl}
          detail={detail}
          canRefresh={capabilities.canEdit}
        />
      ) : null}
      <section>
        <h3 className="text-app-ink mb-3 text-base font-semibold">
          {tc("accessPolicySectionTitle")}
        </h3>
        {capabilities.canManagePolicy ? (
          <PolicyEditor
            collectionId={collectionId}
            collectionName={detail.name}
          />
        ) : (
          <>
            <p className="text-app-ink font-medium">
              {accessPolicyLabel(detail.access_policy, tc)}
            </p>
            <p className="text-app-ink-muted mt-0.5">
              {accessPolicyDescription(detail.access_policy, tc)}
            </p>
          </>
        )}
      </section>
      {hasPermission("ai_security:view") ? (
        <CollectionScopeLabels
          collectionId={collectionId}
          canManage={hasPermission("ai_security:manage")}
        />
      ) : null}
    </>
  );
}
