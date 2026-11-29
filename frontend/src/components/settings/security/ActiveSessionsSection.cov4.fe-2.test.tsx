import { onlineManager } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ActiveSessionsSection } from "@/components/settings/security/ActiveSessionsSection";
import type { getSecurityCapabilities } from "@/lib/api/security";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({ getSessions: vi.fn() }));

vi.mock("@/lib/api/security", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/security")>()),
  getSessions: () => api.getSessions(),
}));

afterEach(() => {
  onlineManager.setOnline(true);
});

describe("ActiveSessionsSection offline", () => {
  it("shows the empty table while the paused query has no data", () => {
    onlineManager.setOnline(false);
    renderWithProviders(
      <ActiveSessionsSection
        capabilities={
          { sessionsEnabled: true } as ReturnType<
            typeof getSecurityCapabilities
          >
        }
      />,
    );

    expect(screen.getByText("No active sessions found.")).toBeInTheDocument();
    expect(api.getSessions).not.toHaveBeenCalled();
  });
});
