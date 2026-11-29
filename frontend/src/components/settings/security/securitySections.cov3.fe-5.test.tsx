import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AiPostureSection } from "@/components/settings/security/AiPostureSection";
import { AuditLogSection } from "@/components/settings/security/AuditLogSection";
import { AuthDiagnosticsSection } from "@/components/settings/security/AuthDiagnosticsSection";
import { RoleAccessSection } from "@/components/settings/security/RoleAccessSection";
import { ApiClientError } from "@/lib/api/errors";
import type { SecurityCapabilities } from "@/lib/api/security";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  getSecurityPosture: vi.fn(),
  getRecentAuditEvents: vi.fn(),
}));

vi.mock("@/lib/api/security", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/security")>();
  return {
    ...actual,
    getSecurityPosture: () => api.getSecurityPosture(),
    getRecentAuditEvents: () => api.getRecentAuditEvents(),
  };
});

const CAPABILITIES: SecurityCapabilities = {
  sessionsEnabled: false,
  revokeSessionEnabled: false,
  revokeAllSessionsEnabled: false,
  loginPolicyEnabled: false,
  postureEnabled: true,
  auditEnabled: true,
  auditExportEnabled: false,
};

function apiError(userMessage: string): ApiClientError {
  return new ApiClientError({
    status: 500,
    code: "failed",
    message: userMessage,
    details: null,
    requestId: null,
    userMessage,
    actionMessage: null,
    retryable: false,
  });
}

beforeEach(() => {
  api.getSecurityPosture.mockReset();
  api.getRecentAuditEvents.mockReset();
});

describe("AiPostureSection errors", () => {
  it("retries a failed posture request", async () => {
    api.getSecurityPosture
      .mockRejectedValueOnce(apiError("Posture unavailable right now."))
      .mockResolvedValue({
        prompt_injection_protection: true,
        citation_validation: true,
        tenant_isolation: true,
        output_validation: true,
        tool_policy_enforced: true,
        last_audit_at: null,
      });
    renderWithProviders(<AiPostureSection capabilities={CAPABILITIES} />);
    expect(
      await screen.findByText("Posture unavailable right now."),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findAllByText("Active")).toHaveLength(5);
    expect(screen.queryByText(/Last audit:/)).not.toBeInTheDocument();
  });
});

describe("AuditLogSection states", () => {
  function renderAudit(
    props: Partial<Parameters<typeof AuditLogSection>[0]> = {},
  ) {
    return renderWithProviders(
      <AuditLogSection
        capabilities={CAPABILITIES}
        isAdmin
        auditPageUrl={null}
        auditExportUrl={null}
        {...props}
      />,
    );
  }

  it("retries a failed audit request", async () => {
    api.getRecentAuditEvents
      .mockRejectedValueOnce(apiError("Audit store is down."))
      .mockResolvedValue([]);
    renderAudit();
    expect(await screen.findByText("Audit store is down.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(
      await screen.findByText("No recent security events."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("No audit log links configured."),
    ).toBeInTheDocument();
  });

  it("links to the audit page and export for admins", async () => {
    api.getRecentAuditEvents.mockResolvedValue([
      {
        id: "evt-1",
        event_type: "auth.login",
        actor_email: "admin@example.com",
        created_at: "2025-05-30T08:00:00Z",
        summary: "Admin signed in",
      },
    ]);
    renderAudit({
      auditPageUrl: "/admin/audit-logs",
      auditExportUrl: "/audit/export",
    });

    expect(await screen.findByText("Admin signed in")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open audit logs" }),
    ).toHaveAttribute("href", "/admin/audit-logs");
    expect(screen.getByRole("link", { name: "Export log" })).toHaveAttribute(
      "href",
      "/audit/export",
    );
  });

  it("hides the export link and skips loading for non-admins", () => {
    renderAudit({ isAdmin: false, auditExportUrl: "/audit/export" });

    expect(
      screen.getByText("Audit log access is restricted to owner/admin roles."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Export log" }),
    ).not.toBeInTheDocument();
    expect(api.getRecentAuditEvents).not.toHaveBeenCalled();
  });

  it("marks the section deployment-controlled when auditing is off", () => {
    renderAudit({
      capabilities: { ...CAPABILITIES, auditEnabled: false },
    });

    expect(screen.getByText("Deployment-controlled")).toBeInTheDocument();
    expect(api.getRecentAuditEvents).not.toHaveBeenCalled();
  });
});

describe("sections without a session", () => {
  it("shows safe fallbacks in the auth diagnostics", () => {
    renderWithProviders(<AuthDiagnosticsSection session={null} />);

    // email and role are unknown; expiry is unknown too
    expect(screen.getAllByText("Unknown")).toHaveLength(3);
    expect(screen.getByText("Not assigned")).toBeInTheDocument();
    expect(screen.getByText("No")).toBeInTheDocument();
  });

  it("says role information is unavailable", () => {
    renderWithProviders(<RoleAccessSection role={null} />);

    expect(
      screen.getByText("Role information unavailable."),
    ).toBeInTheDocument();
    expect(screen.getByText("Unknown")).toBeInTheDocument();
  });
});
