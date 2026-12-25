import { screen } from "@testing-library/react";
import type { ReactElement, ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  tab: null as string | null,
  permissions: new Set<string>(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/admin",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () =>
    new URLSearchParams(state.tab ? { tab: state.tab } : {}),
}));
vi.mock("@/lib/use-permissions", () => ({
  useEffectivePermissions: () => ({
    permissions: null,
    isLoading: false,
    hasPermission: (name: string) => state.permissions.has(name),
  }),
}));

const { stub } = await vi.hoisted(async () => {
  const { createElement } = await import("react");
  return {
    stub: (name: string) => ({
      [name]: ({
        children,
        ...props
      }: Record<string, unknown> & { children?: ReactNode }) =>
        createElement(
          "div",
          { "data-testid": name, "data-props": JSON.stringify(props) },
          children,
        ),
    }),
  };
});

vi.mock("@/components/admin/AdminRolesPage", () => stub("AdminRolesPage"));
vi.mock("@/components/admin/permissions/AccessSection", () =>
  stub("AccessSection"),
);
vi.mock("@/components/admin/AdminAccessDebuggerPage", () =>
  stub("AdminAccessDebuggerPage"),
);
vi.mock("@/components/admin/AdminPermissionsAccessPage", () =>
  stub("AdminPermissionsAccessPage"),
);
vi.mock("@/components/admin/AdminSSOPage", () => stub("AdminSSOPage"));
vi.mock("@/components/admin/AdminSCIMPage", () => stub("AdminSCIMPage"));
vi.mock("@/components/admin/AdminSourceHealthPage", () =>
  stub("AdminSourceHealthPage"),
);
vi.mock("@/components/admin/AdminFreshnessThresholdPage", () =>
  stub("AdminFreshnessThresholdPage"),
);
vi.mock("@/components/admin/AdminAgentPolicyPage", () =>
  stub("AdminAgentPolicyPage"),
);
vi.mock("@/components/admin/AdminChatToolsPage", () =>
  stub("AdminChatToolsPage"),
);
vi.mock("@/components/admin/AdminGovernancePage", () =>
  stub("AdminGovernancePage"),
);
vi.mock("@/components/admin/AdminMCPPage", () => stub("AdminMCPPage"));
vi.mock("@/components/admin/AdminTrustAnalyticsPage", () =>
  stub("AdminTrustAnalyticsPage"),
);
vi.mock("@/components/admin/AdminQueryAnalyticsPage", () =>
  stub("AdminQueryAnalyticsPage"),
);
vi.mock("@/components/admin/AdminObservabilityPage", () =>
  stub("AdminObservabilityPage"),
);
vi.mock("@/components/admin/AdminMonitoringPage", () =>
  stub("AdminMonitoringPage"),
);
vi.mock("@/components/admin/AdminSystemHealthPage", () =>
  stub("AdminSystemHealthPage"),
);
vi.mock("@/components/admin/AdminAIResponsePolicyPage", () =>
  stub("AdminAIResponsePolicyPage"),
);
vi.mock("@/components/admin/AdminModelProviderPage", () =>
  stub("AdminModelProviderPage"),
);
vi.mock("@/components/admin/AdminModelKeysPage", () =>
  stub("AdminModelKeysPage"),
);
vi.mock("@/components/admin/AdminModelProfilesPage", () =>
  stub("AdminModelProfilesPage"),
);
vi.mock("@/components/admin/AdminModelDiagnosticsPage", () =>
  stub("AdminModelDiagnosticsPage"),
);
vi.mock("@/components/admin/AdminFailedJobsPage", () =>
  stub("AdminFailedJobsPage"),
);
vi.mock("@/components/admin/AdminDeletionStatusPage", () =>
  stub("AdminDeletionStatusPage"),
);
vi.mock("@/components/admin/AdminOnboardingPage", () =>
  stub("AdminOnboardingPage"),
);
vi.mock("@/components/admin/AdminWorkspacePortabilityPage", () =>
  stub("AdminWorkspacePortabilityPage"),
);
vi.mock("@/components/settings/RagProfilesSection", () =>
  stub("RagProfilesSection"),
);
vi.mock("@/components/settings/PromptTemplatesSection", () =>
  stub("PromptTemplatesSection"),
);
vi.mock("@/components/settings/ChunkingProfilesSection", () =>
  stub("ChunkingProfilesSection"),
);
vi.mock("@/components/settings/SecuritySettingsTab", () =>
  stub("SecuritySettingsTab"),
);
vi.mock("@/components/settings/BillingSettingsTab", () =>
  stub("BillingSettingsTab"),
);
vi.mock("@/components/settings/organization/IngestionDefaultsSection", () =>
  stub("IngestionDefaultsSection"),
);
vi.mock("@/components/settings/organization/WorkspaceDefaultsSection", () =>
  stub("WorkspaceDefaultsSection"),
);
vi.mock("@/components/settings/organization/OrgProfileSection", () =>
  stub("OrgProfileSection"),
);
vi.mock("@/components/settings/organization/DangerZoneSection", () =>
  stub("DangerZoneSection"),
);

import { AccessCheckerPage } from "@/components/admin/console/AccessCheckerPage";
import { AdminOverviewPage } from "@/components/admin/console/AdminOverviewPage";
import { AgentSettingsPage } from "@/components/admin/console/AgentSettingsPage";
import { AnswerQualityPage } from "@/components/admin/console/AnswerQualityPage";
import { AnswerSettingsPage } from "@/components/admin/console/AnswerSettingsPage";
import { BillingPage } from "@/components/admin/console/BillingPage";
import { DataPage } from "@/components/admin/console/DataPage";
import { DefaultsPage } from "@/components/admin/console/DefaultsPage";
import { ModelsPage } from "@/components/admin/console/ModelsPage";
import { OrganizationPage } from "@/components/admin/console/OrganizationPage";
import { ProcessingPage } from "@/components/admin/console/ProcessingPage";
import { RolesConsolePage } from "@/components/admin/console/RolesConsolePage";
import { SecurityPolicyPage } from "@/components/admin/console/SecurityPolicyPage";
import { SignInPage } from "@/components/admin/console/SignInPage";
import { SourceHealthPage } from "@/components/admin/console/SourceHealthPage";
import { SystemHealthPage } from "@/components/admin/console/SystemHealthPage";
import type { AppRole, AuthenticatedSession } from "@/lib/auth-session";
import { renderWithProviders } from "@/test/render";

function sessionFor(role: AppRole): AuthenticatedSession {
  return {
    userId: "user-1",
    email: "person@example.com",
    role,
    organizationId: "org-1",
    organizationName: "Acme",
    accessToken: "token",
  };
}

const render = (page: ReactElement, role: AppRole = "owner") =>
  renderWithProviders(page, { session: sessionFor(role) });

beforeEach(() => {
  state.tab = null;
  state.permissions = new Set();
});

const TABBED: [string, () => ReactElement, [string, string][]][] = [
  [
    "Roles and access",
    RolesConsolePage,
    [
      ["roles", "AdminRolesPage"],
      ["matrix", "AccessSection"],
      ["access", "AccessSection"],
      ["denies", "AccessSection"],
      ["conflicts", "AccessSection"],
    ],
  ],
  [
    "Access checker",
    AccessCheckerPage,
    [
      ["check", "AdminAccessDebuggerPage"],
      ["report", "AdminPermissionsAccessPage"],
    ],
  ],
  [
    "Single sign-on",
    SignInPage,
    [
      ["saml", "AdminSSOPage"],
      ["provisioning", "AdminSCIMPage"],
    ],
  ],
  [
    "Document processing",
    ProcessingPage,
    [
      ["rules", "IngestionDefaultsSection"],
      ["chunking", "ChunkingProfilesSection"],
      ["failed", "AdminFailedJobsPage"],
      ["deletions", "AdminDeletionStatusPage"],
    ],
  ],
  [
    "Source health",
    SourceHealthPage,
    [
      ["health", "AdminSourceHealthPage"],
      ["rules", "AdminFreshnessThresholdPage"],
    ],
  ],
  [
    "AI models",
    ModelsPage,
    [
      ["models", "AdminModelProviderPage"],
      ["profiles", "AdminModelProfilesPage"],
      ["diagnostics", "AdminModelDiagnosticsPage"],
    ],
  ],
  [
    "Answer settings",
    AnswerSettingsPage,
    [
      ["retrieval", "RagProfilesSection"],
      ["policy", "AdminAIResponsePolicyPage"],
      ["prompts", "PromptTemplatesSection"],
    ],
  ],
  [
    "Agents and tools",
    AgentSettingsPage,
    [
      ["budgets", "AdminAgentPolicyPage"],
      ["tools", "AdminChatToolsPage"],
      ["approvals", "AdminGovernancePage"],
      ["external", "AdminMCPPage"],
    ],
  ],
  [
    "Answer quality",
    AnswerQualityPage,
    [
      ["trust", "AdminTrustAnalyticsPage"],
      ["gaps", "AdminQueryAnalyticsPage"],
    ],
  ],
  [
    "Defaults",
    DefaultsPage,
    [
      ["defaults", "WorkspaceDefaultsSection"],
      ["onboarding", "AdminOnboardingPage"],
    ],
  ],
  [
    "System health",
    SystemHealthPage,
    [
      ["overview", "AdminObservabilityPage"],
      ["services", "AdminMonitoringPage"],
      ["components", "AdminSystemHealthPage"],
    ],
  ],
];

describe("admin pages made of tabs", () => {
  it.each(TABBED)("%s opens each former page", async (title, Page, tabs) => {
    for (const [id, component] of [[null, tabs[0][1]] as const, ...tabs]) {
      state.tab = id;
      const view = render(<Page />);
      expect(
        screen.getByRole("heading", { level: 1, name: title }),
      ).toBeInTheDocument();
      const labels = screen.getAllByRole("tab");
      expect(labels).toHaveLength(tabs.length);
      // A missing message would show its key.
      for (const label of labels) expect(label.textContent).not.toMatch(/\./);
      expect(await screen.findByTestId(component)).toBeInTheDocument();
      expect(document.querySelectorAll("[data-testid]")).toHaveLength(1);
      view.unmount();
    }
  });

  it("shows the keys tab only with its own permission", async () => {
    state.permissions = new Set(["model_credentials:view"]);
    state.tab = "keys";
    render(<ModelsPage />);
    expect(screen.getAllByRole("tab")).toHaveLength(4);
    expect(await screen.findByTestId("AdminModelKeysPage")).toBeInTheDocument();
  });
});

describe("admin pages made of one section", () => {
  it.each([
    ["SecuritySettingsTab", SecurityPolicyPage],
    ["BillingSettingsTab", BillingPage],
  ])("mounts %s", (component, Page) => {
    render(<Page />);
    expect(screen.getByTestId(component)).toBeInTheDocument();
  });

  it("gives the organization profile its billing link", () => {
    const view = render(<OrganizationPage />, "admin");
    const props = () =>
      JSON.parse(screen.getByTestId("OrgProfileSection").dataset.props ?? "");
    expect(props()).toMatchObject({
      isAdmin: true,
      billingHref: "/admin/organization/billing",
    });
    view.unmount();

    vi.stubEnv(
      "NEXT_PUBLIC_SETTINGS_BILLING_URL",
      "https://billing.example.com",
    );
    render(<OrganizationPage />, "admin");
    expect(props().billingHref).toBe("https://billing.example.com");
    vi.unstubAllEnvs();
  });

  it("grants nothing before there is a session", () => {
    renderWithProviders(<DataPage />);
    expect(screen.queryByTestId("DangerZoneSection")).toBeNull();
  });

  it("shows the danger zone to owners only", () => {
    const view = render(<DataPage />, "owner");
    expect(screen.getByTestId("DangerZoneSection")).toBeInTheDocument();
    view.unmount();
    render(<DataPage />, "admin");
    expect(
      screen.getByTestId("AdminWorkspacePortabilityPage"),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("DangerZoneSection")).toBeNull();
  });
});

describe("admin overview", () => {
  it("lists every group and page an owner can open", () => {
    render(<AdminOverviewPage />);
    expect(
      screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent),
    ).toEqual([
      "People",
      "Sources",
      "AI and answers",
      "Insights",
      "Security",
      "Developers",
      "Organization",
      "System",
    ]);
    expect(screen.getByRole("link", { name: /^Audit log/ })).toHaveAttribute(
      "href",
      "/admin/security/audit-log",
    );
  });

  it("lists only what a narrow role can open", () => {
    render(<AdminOverviewPage />, "billing_admin");
    const links = screen.getAllByRole("link");
    expect(links.length).toBeGreaterThan(0);
    expect(screen.queryByRole("link", { name: /^Members/ })).toBeNull();
  });

  it("renders nothing without a session", () => {
    const { container } = renderWithProviders(<AdminOverviewPage />);
    expect(container).toBeEmptyDOMElement();
  });
});
