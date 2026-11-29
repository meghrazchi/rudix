import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const { redirectMock, useRequestLocaleMock } = vi.hoisted(() => ({
  redirectMock: vi.fn(),
  useRequestLocaleMock: vi.fn(),
}));

vi.mock("next/navigation", () => ({ redirect: redirectMock }));
vi.mock("@/i18n/request-locale", () => ({
  useRequestLocale: useRequestLocaleMock,
}));

function stub(testId: string) {
  function Stub() {
    return <div data-testid={testId} />;
  }
  return Stub;
}

vi.mock("@/components/connectors/ConnectorNewPage", () => ({
  ConnectorNewPage: ({ providerKey }: { providerKey: string }) => (
    <div data-testid="connector-new">{providerKey}</div>
  ),
}));
vi.mock("@/components/admin/AdminAuditLogsPage", () => ({
  AdminAuditLogsPage: stub("audit-logs"),
}));
vi.mock("@/components/admin/AdminFeatureFlagsPage", () => ({
  AdminFeatureFlagsPage: stub("feature-flags"),
}));
vi.mock("@/components/admin/AdminModelDiagnosticsPage", () => ({
  AdminModelDiagnosticsPage: stub("model-diagnostics"),
}));
vi.mock("@/components/admin/AdminPermissionsAccessPage", () => ({
  AdminPermissionsAccessPage: stub("permissions-access"),
}));
vi.mock("@/components/admin/AdminSCIMPage", () => ({
  AdminSCIMPage: stub("scim"),
}));
vi.mock("@/components/admin/AdminSystemHealthPage", () => ({
  AdminSystemHealthPage: stub("system-health"),
}));
vi.mock("@/components/admin/AdminUsageAdoptionPage", () => ({
  AdminUsageAdoptionPage: stub("usage-adoption"),
}));
vi.mock("@/components/dashboard/DashboardPage", () => ({
  DashboardPage: stub("dashboard"),
}));
vi.mock("@/components/settings/SettingsPage", () => ({
  SettingsPage: stub("settings"),
}));
vi.mock("@/components/public/PublicMarketingLayout", () => ({
  PublicMarketingLayout: ({
    children,
    pageLabel,
  }: {
    children: React.ReactNode;
    pageLabel: string;
  }) => (
    <main aria-label={pageLabel} data-testid="layout">
      {children}
    </main>
  ),
}));
vi.mock("@/components/public/pages/legal/DataProcessingAddendumPage", () => ({
  DataProcessingAddendumPage: stub("dpa-body"),
}));

import AuditLogsRoute from "./(app)/admin/audit-logs/page";
import FeatureFlagsRoute from "./(app)/admin/feature-flags/page";
import ModelDiagnosticsRoute from "./(app)/admin/model-diagnostics/page";
import PermissionsAccessRoute from "./(app)/admin/permissions-access/page";
import ScimRoute from "./(app)/admin/scim/page";
import SystemHealthRoute from "./(app)/admin/system-health/page";
import UsageAdoptionRoute from "./(app)/admin/usage-adoption/page";
import ConnectorNewRoute from "./(app)/connectors/new/[providerKey]/page";
import DashboardRoute from "./(app)/dashboard/page";
import SettingsRoute from "./(app)/settings/page";
import SettingsConnectorDetail from "./(app)/settings/connectors/[connectionId]/page";
import DpaPage, {
  generateMetadata as dpaMetadata,
} from "./[locale]/(public)/legal/dpa/page";

describe("thin route pages", () => {
  it.each([
    ["audit-logs", AuditLogsRoute],
    ["feature-flags", FeatureFlagsRoute],
    ["model-diagnostics", ModelDiagnosticsRoute],
    ["permissions-access", PermissionsAccessRoute],
    ["scim", ScimRoute],
    ["system-health", SystemHealthRoute],
    ["usage-adoption", UsageAdoptionRoute],
    ["dashboard", DashboardRoute],
    ["settings", SettingsRoute],
  ])("renders the %s feature page", (testId, Route) => {
    render(<Route />);
    expect(screen.getByTestId(testId)).toBeInTheDocument();
  });

  it("decodes the provider key on the connector wizard route", async () => {
    render(
      await ConnectorNewRoute({
        params: Promise.resolve({ providerKey: "google%20drive" }),
      }),
    );
    expect(screen.getByTestId("connector-new")).toHaveTextContent(
      "google drive",
    );
  });

  it("redirects legacy settings connector detail to /connectors", async () => {
    await SettingsConnectorDetail({
      params: Promise.resolve({ connectionId: "conn%2F1" }),
    });
    expect(redirectMock).toHaveBeenCalledWith("/connectors/conn/1");
  });

  it("renders the DPA page and sets the request locale", () => {
    const params = Promise.resolve({ locale: "de" });
    render(<DpaPage params={params} />);
    expect(useRequestLocaleMock).toHaveBeenCalledWith(params);
    expect(screen.getByTestId("layout")).toHaveAttribute(
      "aria-label",
      "Rudix data processing addendum",
    );
    expect(screen.getByTestId("dpa-body")).toBeInTheDocument();
  });

  it("defines localized metadata for the DPA page", async () => {
    const metadata = await dpaMetadata({
      params: Promise.resolve({ locale: "fr" }),
    });
    expect(metadata.alternates?.canonical).toContain("/fr/legal/dpa");
  });
});
