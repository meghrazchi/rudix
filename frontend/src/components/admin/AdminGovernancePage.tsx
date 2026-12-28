"use client";

import { AgentRulesForm } from "@/components/admin/governance/AgentRulesForm";
import { GovernanceWarnings } from "@/components/admin/governance/GovernanceWarnings";
import { useGovernance } from "@/components/admin/governance/use-governance";
import { TabPage } from "@/components/admin/kit/AdminPage";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { SectionState } from "@/components/ui/SectionState";
import { canViewAdminUsage } from "@/lib/dashboard";
import { useAuthSession } from "@/lib/use-auth-session";

/** What agents may do on their own. */
export function AdminGovernancePage() {
  const { state } = useAuthSession();
  return canViewAdminUsage(state.session?.role) ? (
    <Rules />
  ) : (
    <ForbiddenState />
  );
}

function Rules() {
  const query = useGovernance();
  return (
    <TabPage narrow>
      <SectionState
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
      >
        {query.data ? (
          <>
            <GovernanceWarnings warnings={query.data.warnings} />
            <AgentRulesForm data={query.data} />
          </>
        ) : null}
      </SectionState>
    </TabPage>
  );
}
