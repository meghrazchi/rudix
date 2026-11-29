import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  session: null as null | { role: string },
  roleAccessRole: undefined as unknown,
  loginPolicyProps: undefined as unknown,
  dangerSession: undefined as unknown,
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: mocks.session },
  }),
}));

vi.mock("@/components/settings/ChunkingProfilesSection", () => ({
  ChunkingProfilesSection: () => <div data-testid="chunking" />,
}));
vi.mock("@/components/settings/PromptTemplatesSection", () => ({
  PromptTemplatesSection: () => <div data-testid="prompts" />,
}));
vi.mock("@/components/settings/organization/OrgProfileSection", () => ({
  OrgProfileSection: (props: { isAdmin: boolean; billingHref: string }) => (
    <div data-testid="org-profile">{`${props.isAdmin}:${props.billingHref}`}</div>
  ),
}));
vi.mock("@/components/settings/organization/WorkspaceDefaultsSection", () => ({
  WorkspaceDefaultsSection: () => <div />,
}));
vi.mock("@/components/settings/organization/IngestionDefaultsSection", () => ({
  IngestionDefaultsSection: () => <div />,
}));
vi.mock("@/components/settings/organization/DangerZoneSection", () => ({
  DangerZoneSection: () => <div data-testid="danger-zone" />,
}));
vi.mock("@/components/settings/security/AuthDiagnosticsSection", () => ({
  AuthDiagnosticsSection: () => <div />,
}));
vi.mock("@/components/settings/security/ActiveSessionsSection", () => ({
  ActiveSessionsSection: () => <div />,
}));
vi.mock("@/components/settings/security/LoginPolicySection", () => ({
  LoginPolicySection: (props: unknown) => {
    mocks.loginPolicyProps = props;
    return <div />;
  },
}));
vi.mock("@/components/settings/security/MfaSection", () => ({
  MfaSection: () => <div />,
}));
vi.mock("@/components/settings/security/RoleAccessSection", () => ({
  RoleAccessSection: ({ role }: { role: unknown }) => {
    mocks.roleAccessRole = role;
    return <div data-testid="role-access" />;
  },
}));
vi.mock("@/components/settings/security/RateLimitsSection", () => ({
  RateLimitsSection: () => <div />,
}));
vi.mock("@/components/settings/security/AiPostureSection", () => ({
  AiPostureSection: () => <div />,
}));
vi.mock("@/components/settings/security/AuditLogSection", () => ({
  AuditLogSection: () => <div />,
}));

import { OrganizationSettingsTab } from "@/components/settings/OrganizationSettingsTab";
import { SecuritySettingsTab } from "@/components/settings/SecuritySettingsTab";
import { renderWithProviders } from "@/test/render";

beforeEach(() => {
  mocks.session = null;
  mocks.roleAccessRole = undefined;
  mocks.loginPolicyProps = undefined;
});

describe("OrganizationSettingsTab without a session", () => {
  it("treats the visitor as a non-admin and hides the danger zone", () => {
    renderWithProviders(<OrganizationSettingsTab />);
    expect(screen.getByTestId("org-profile")).toHaveTextContent("false:");
    expect(screen.queryByTestId("danger-zone")).toBeNull();
    expect(screen.queryByRole("link", { name: /admin/i })).toBeNull();
    expect(screen.getByTestId("chunking")).toBeInTheDocument();
    expect(screen.getByTestId("prompts")).toBeInTheDocument();
  });

  it("shows the admin link for admins and the danger zone only to owners", () => {
    mocks.session = { role: "admin" };
    const first = renderWithProviders(<OrganizationSettingsTab />);
    expect(screen.getByTestId("org-profile")).toHaveTextContent("true:");
    expect(screen.getByRole("link", { name: /admin/i })).toHaveAttribute(
      "href",
      "/admin",
    );
    expect(screen.queryByTestId("danger-zone")).toBeNull();
    first.unmount();
    mocks.session = { role: "owner" };
    renderWithProviders(<OrganizationSettingsTab />);
    expect(screen.getByTestId("danger-zone")).toBeInTheDocument();
  });
});

describe("SecuritySettingsTab without a session", () => {
  it("passes a null role and no admin rights to the sections", () => {
    renderWithProviders(<SecuritySettingsTab />);
    expect(mocks.roleAccessRole).toBeNull();
    expect((mocks.loginPolicyProps as { isAdmin: boolean }).isAdmin).toBe(
      false,
    );
  });

  it("passes the role and admin rights for admins", () => {
    mocks.session = { role: "admin" };
    renderWithProviders(<SecuritySettingsTab />);
    expect(mocks.roleAccessRole).toBe("admin");
    expect((mocks.loginPolicyProps as { isAdmin: boolean }).isAdmin).toBe(true);
  });
});
