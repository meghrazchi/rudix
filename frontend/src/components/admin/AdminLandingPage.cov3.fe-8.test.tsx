import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AdminLandingPage } from "@/components/admin/AdminLandingPage";

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));

afterEach(() => {
  vi.unstubAllEnvs();
});

function monitoringCard() {
  const heading = screen.getByRole("heading", { name: "Service Monitoring" });
  return within(heading.parentElement as HTMLElement);
}

describe("AdminLandingPage monitoring availability", () => {
  it("treats a blank monitoring URL as not configured", () => {
    vi.stubEnv("NEXT_PUBLIC_ADMIN_MONITORING_URL", "   ");
    render(<AdminLandingPage />);
    expect(monitoringCard().getByText("UNAVAILABLE")).toBeInTheDocument();
    expect(
      monitoringCard().getByRole("link", { name: "View setup details" }),
    ).toHaveAttribute("href", "/admin/monitoring");
  });

  it("offers the card when a monitoring URL is configured", () => {
    vi.stubEnv("NEXT_PUBLIC_ADMIN_MONITORING_URL", "https://mon.example.com");
    render(<AdminLandingPage />);
    expect(monitoringCard().queryByText("UNAVAILABLE")).toBeNull();
    expect(
      monitoringCard().getByRole("link", { name: /Open Service Monitoring/ }),
    ).toHaveAttribute("href", "/admin/monitoring");
  });
});
