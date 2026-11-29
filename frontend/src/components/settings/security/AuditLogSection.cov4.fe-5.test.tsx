import { onlineManager } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AuditLogSection } from "@/components/settings/security/AuditLogSection";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({ getRecentAuditEvents: vi.fn() }));

vi.mock("@/lib/api/security", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/security")>()),
  getRecentAuditEvents: () => api.getRecentAuditEvents(),
}));

describe("AuditLogSection while offline", () => {
  afterEach(() => {
    onlineManager.setOnline(true);
  });

  it("shows no events while the request is paused", () => {
    onlineManager.setOnline(false);
    renderWithProviders(
      <AuditLogSection
        capabilities={{
          sessionsEnabled: false,
          revokeSessionEnabled: false,
          revokeAllSessionsEnabled: false,
          loginPolicyEnabled: false,
          postureEnabled: false,
          auditEnabled: true,
          auditExportEnabled: false,
        }}
        isAdmin
        auditPageUrl={null}
        auditExportUrl={null}
      />,
    );
    expect(screen.getByText("No recent security events.")).toBeInTheDocument();
    expect(api.getRecentAuditEvents).not.toHaveBeenCalled();
  });
});
