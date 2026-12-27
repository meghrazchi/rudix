import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ServiceStatusBanner } from "@/components/admin/ServiceStatusBanner";

const m = vi.hoisted(() => ({
  status: "authenticated" as string,
  banner: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: { status: m.status, session: null } }),
}));
vi.mock("@/lib/realtime/polling", () => ({
  useRealtimeAwareInterval: () => false,
}));
vi.mock("@/lib/api/incidents", () => ({
  getStatusBanner: () => m.banner(),
}));

function renderBanner() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ServiceStatusBanner />
    </QueryClientProvider>,
  );
}

function banner(over: Record<string, unknown> = {}) {
  return {
    has_active_incident: true,
    has_active_maintenance: false,
    highest_severity: "critical",
    banner_message: "Search is degraded",
    ...over,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  m.status = "authenticated";
});

describe("ServiceStatusBanner cov2", () => {
  it.each([
    ["critical", "bg-app-danger-soft"],
    ["high", "bg-app-warning-soft"],
    ["medium", "bg-app-warning-soft"],
    ["low", "bg-app-subtle"],
    ["unheard-of", "bg-app-warning-soft"],
    [null, "bg-app-warning-soft"],
  ])("colours an incident of severity %s", async (severity, cls) => {
    m.banner.mockResolvedValue(banner({ highest_severity: severity }));
    renderBanner();
    const status = await screen.findByRole("status");
    expect(status).toHaveClass(cls);
    expect(status).toHaveTextContent("Incident");
    expect(status).toHaveTextContent("Search is degraded");
  });

  it("shows maintenance with a neutral style and default message", async () => {
    m.banner.mockResolvedValue(
      banner({
        has_active_incident: false,
        has_active_maintenance: true,
        banner_message: null,
      }),
    );
    renderBanner();
    const status = await screen.findByRole("status");
    expect(status).toHaveClass("bg-app-subtle");
    expect(status).toHaveTextContent("Maintenance");
    expect(status).toHaveTextContent("Planned maintenance is in progress.");
  });

  it("falls back to the default incident message", async () => {
    m.banner.mockResolvedValue(banner({ banner_message: null }));
    renderBanner();
    expect(await screen.findByRole("status")).toHaveTextContent(
      "We are looking into a problem with the service.",
    );
  });

  it("renders nothing without active incidents or maintenance", async () => {
    m.banner.mockResolvedValue(
      banner({ has_active_incident: false, has_active_maintenance: false }),
    );
    const { container } = renderBanner();
    await waitFor(() => expect(m.banner).toHaveBeenCalled());
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });

  it("does not fetch for unauthenticated visitors", () => {
    m.status = "unauthenticated";
    const { container } = renderBanner();
    expect(m.banner).not.toHaveBeenCalled();
    expect(container).toBeEmptyDOMElement();
  });
});
