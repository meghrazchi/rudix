import type { ComponentType, ReactElement } from "react";
import { describe, expect, it } from "vitest";

import { MOVED_ROUTES } from "../../../config/route-redirects.mjs";

type PageModule = { default: () => ReactElement };

/** The routes of UI-02: every page file only mounts one component. */
const PAGES = import.meta.glob<PageModule>([
  "./admin/**/page.tsx",
  "./connectors/page.tsx",
  "./insights/page.tsx",
  "./settings/page.tsx",
  "!./admin/error-probe/**",
]);

const COMPONENTS: Record<string, string> = {
  "/admin": "AdminOverviewPage",
  "/admin/people/members": "AdminTeamPage",
  "/admin/people/roles": "RolesConsolePage",
  "/admin/people/access": "AccessCheckerPage",
  "/admin/people/sso": "SignInPage",
  "/admin/sources/connectors": "ConnectorsPage",
  "/admin/sources/processing": "ProcessingPage",
  "/admin/sources/metadata": "AdminTaxonomyPage",
  "/admin/sources/health": "SourceHealthPage",
  "/admin/sources/verified-answers": "AdminVerifiedAnswersPage",
  "/admin/sources/memory": "AdminOrgMemoryPage",
  "/admin/ai/models": "ModelsPage",
  "/admin/ai/answers": "AnswerSettingsPage",
  "/admin/ai/agents": "AgentSettingsPage",
  "/admin/ai/automations": "AdminAutomationsPage",
  "/admin/ai/bots": "AdminBotsPage",
  "/admin/insights/usage": "AdminUsagePage",
  "/admin/insights/adoption": "AdminUsageAdoptionPage",
  "/admin/insights/quality": "AnswerQualityPage",
  "/admin/insights/feedback": "AdminFeedbackReviewPage",
  "/admin/insights/safety": "AdminSafetyEvalPage",
  "/admin/insights/graph": "AdminGraphObservabilityPage",
  "/admin/security": "AdminSecurityCenterPage",
  "/admin/security/policy": "SecurityPolicyPage",
  "/admin/security/audit-log": "AdminAuditLogsPage",
  "/admin/security/data": "DataPage",
  "/admin/developers/api-keys": "AdminApiKeysPage",
  "/admin/developers/service-accounts": "AdminServiceAccountsPage",
  "/admin/developers/webhooks": "AdminWebhooksPage",
  "/admin/organization": "OrganizationPage",
  "/admin/organization/defaults": "DefaultsPage",
  "/admin/organization/billing": "BillingPage",
  "/admin/organization/limits": "AdminQuotasPage",
  "/admin/organization/email": "AdminEmailPage",
  "/admin/organization/features": "AdminFeatureFlagsPage",
  "/admin/system/health": "SystemHealthPage",
  "/admin/system/incidents": "AdminStatusPage",
  "/admin/system/search-index": "AdminVectorIndexPage",
  "/admin/system/troubleshooting": "AdminTroubleshootingBundlePage",
  "/connectors": "ConnectedSourcesPage",
  "/insights": "DashboardPage",
  "/settings": "SettingsRedirect",
};

const routeOf = (file: string) =>
  file.replace(/^\./, "").replace(/\/page\.tsx$/, "");

describe("signed-in route pages", () => {
  it("lists every page file of the new structure", () => {
    expect(Object.keys(PAGES).map(routeOf).sort()).toEqual(
      Object.keys(COMPONENTS).sort(),
    );
  });

  it.each(Object.entries(PAGES))(
    "%s mounts its component",
    { timeout: 30_000 },
    async (file, load) => {
      const element = (await load()).default();
      expect((element.type as ComponentType).name).toBe(
        COMPONENTS[routeOf(file)],
      );
    },
  );

  it("never redirects an address that has a page", () => {
    const pages = new Set(Object.keys(COMPONENTS));
    for (const [from] of MOVED_ROUTES) expect(pages).not.toContain(from);
  });
});
