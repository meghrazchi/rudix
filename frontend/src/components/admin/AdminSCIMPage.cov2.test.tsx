import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSCIMPage } from "@/components/admin/AdminSCIMPage";

const m = vi.hoisted(() => ({
  role: "owner" as string,
  config: vi.fn(),
  enable: vi.fn(),
  rotate: vi.fn(),
  disable: vi.fn(),
  domains: vi.fn(),
  initiate: vi.fn(),
  check: vi.fn(),
  remove: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "u",
        email: "o@example.com",
        organizationId: "org-1",
        organizationName: "Org",
        role: m.role,
      },
    },
  }),
}));

vi.mock("@/lib/api/scim", () => ({
  getSCIMConfig: () => m.config(),
  enableSCIM: () => m.enable(),
  rotateSCIMToken: () => m.rotate(),
  disableSCIM: () => m.disable(),
  listDomainVerifications: () => m.domains(),
  initiateDomainVerification: (p: unknown) => m.initiate(p),
  checkDomainVerification: (id: string) => m.check(id),
  deleteDomainVerification: (id: string) => m.remove(id),
}));

const config = (over: Record<string, unknown> = {}) => ({
  id: "c1",
  organization_id: "org-1",
  enabled: true,
  token_hint: "wxyz",
  scim_base_url: "https://api.example.com/scim/v2",
  last_sync_at: null,
  last_sync_error: null,
  provisioned_count: 5,
  deprovisioned_count: 2,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  ...over,
});

const domain = (over: Record<string, unknown> = {}) => ({
  id: "d1",
  organization_id: "org-1",
  domain: "acme.com",
  status: "pending",
  verification_token: "tok",
  txt_record_name: "_rudix.acme.com",
  txt_record_value: "rudix-verify=abc",
  verified_at: null,
  last_checked_at: "2026-01-02T00:00:00Z",
  failure_reason: "TXT record not found",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  ...over,
});

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AdminSCIMPage />
    </QueryClientProvider>,
  );
}

describe("AdminSCIMPage cov2", () => {
  beforeEach(() => {
    m.role = "owner";
    for (const f of Object.values(m))
      if (typeof f === "function") f.mockReset();
    m.config.mockResolvedValue(config());
    m.domains.mockResolvedValue([]);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: vi.fn().mockResolvedValue(undefined) },
      configurable: true,
    });
  });

  it("replaces an existing domain record when verification is re-initiated", async () => {
    m.domains.mockResolvedValue([domain({ status: "pending" })]);
    m.initiate.mockResolvedValue(
      domain({ status: "verified", failure_reason: null }),
    );
    renderPage();
    await screen.findByText("TXT record not found");
    await userEvent.type(
      screen.getByPlaceholderText("company.com"),
      "acme.com",
    );
    await userEvent.click(screen.getByRole("button", { name: "Add Domain" }));
    await waitFor(() => expect(m.initiate).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.queryByText("TXT record not found")).toBeNull(),
    );
    expect(screen.getAllByText("acme.com")).toHaveLength(1);
  });

  it("treats a failed domains query as an empty list", async () => {
    m.domains.mockRejectedValue(new Error("domains down"));
    renderPage();
    expect(
      await screen.findByText("…wxyz", {}, { timeout: 8000 }),
    ).toBeVisible();
    expect(screen.queryByText("acme.com")).toBeNull();
  }, 15000);

  it("shows the last sync without an error suffix", async () => {
    m.config.mockResolvedValue(
      config({ last_sync_at: "2026-01-03T00:00:00Z", last_sync_error: null }),
    );
    renderPage();
    await screen.findByText(new Date("2026-01-03T00:00:00Z").toLocaleString());
    expect(screen.queryByText(/Error:/)).toBeNull();
  });

  it("starts the domain list from scratch when the domains query failed", async () => {
    m.domains.mockRejectedValue(new Error("domains down"));
    m.initiate.mockResolvedValue(domain({ id: "d5", domain: "fresh.com" }));
    renderPage();
    const input = await screen.findByPlaceholderText(
      "company.com",
      {},
      { timeout: 8000 },
    );
    await userEvent.type(input, "fresh.com");
    await userEvent.click(screen.getByRole("button", { name: "Add Domain" }));
    expect(await screen.findByText("fresh.com")).toBeVisible();
  }, 15000);

  it("shows forbidden when only the domains endpoint is denied", async () => {
    m.domains.mockRejectedValue({ status: 403 });
    renderPage();
    expect(
      await screen.findByText(/Only organization owners and administrators/),
    ).toBeVisible();
  });

  it("retries a failed config load", async () => {
    m.config.mockRejectedValue(new Error("down"));
    renderPage();
    const retry = await screen.findByRole(
      "button",
      { name: /retry|try again/i },
      { timeout: 8000 },
    );
    m.config.mockResolvedValue(config());
    await userEvent.click(retry);
    expect(await screen.findByText("…wxyz")).toBeVisible();
  }, 15000);

  it("shows an enabling label while SCIM is being enabled", async () => {
    m.config.mockResolvedValue(null);
    m.enable.mockReturnValue(new Promise(() => {}));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Enable SCIM" }),
    );
    expect(
      await screen.findByRole("button", { name: "Enabling…" }),
    ).toBeDisabled();
  });

  it("shows pending labels in the disable and rotate confirmations", async () => {
    m.disable.mockReturnValue(new Promise(() => {}));
    const first = renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Disable SCIM" }),
    );
    const modal = screen
      .getByText("Disable SCIM?")
      .closest("div")!.parentElement!;
    await userEvent.click(
      within(modal).getByRole("button", { name: "Disable SCIM" }),
    );
    expect(
      await screen.findByRole("button", { name: "Disabling…" }),
    ).toBeDisabled();
    first.unmount();

    m.rotate.mockReturnValue(new Promise(() => {}));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Rotate Token" }),
    );
    const rotate = screen
      .getByText("Rotate SCIM token?")
      .closest("div")!.parentElement!;
    await userEvent.click(
      within(rotate).getByRole("button", { name: "Rotate Token" }),
    );
    expect(
      await screen.findByRole("button", { name: "Rotating…" }),
    ).toBeDisabled();
  });

  it("cancels the disable confirmation", async () => {
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Disable SCIM" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Disable SCIM?")).toBeNull();
    expect(m.disable).not.toHaveBeenCalled();
  });

  it("shows checking and removing indicators on the matching domain only", async () => {
    m.domains.mockResolvedValue([
      domain(),
      domain({ id: "d2", domain: "other.com" }),
    ]);
    m.check.mockReturnValue(new Promise(() => {}));
    m.remove.mockReturnValue(new Promise(() => {}));
    renderPage();
    await screen.findByText("other.com");
    const checks = screen.getAllByRole("button", { name: "Check DNS" });
    await userEvent.click(checks[0]);
    expect(
      await screen.findByRole("button", { name: "Checking…" }),
    ).toBeDisabled();
    expect(screen.getAllByRole("button", { name: "Check DNS" })).toHaveLength(
      1,
    );
    await userEvent.click(screen.getAllByRole("button", { name: "Remove" })[1]);
    expect(await screen.findByRole("button", { name: "…" })).toBeDisabled();
  });

  it("resets the copied labels on the config fields and the revealed token", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    m.rotate.mockResolvedValue({ config: config(), bearer_token: "NEW-TOKEN" });
    renderPage();
    await screen.findByText("…wxyz");
    await user.click(screen.getAllByRole("button", { name: "Copy" })[0]);
    expect(await screen.findByText("Copied!")).toBeVisible();
    await vi.advanceTimersByTimeAsync(1600);
    await waitFor(() => expect(screen.queryByText("Copied!")).toBeNull());

    await user.click(screen.getByRole("button", { name: "Rotate Token" }));
    const modal = screen
      .getByText("Rotate SCIM token?")
      .closest("div")!.parentElement!;
    await user.click(
      within(modal).getByRole("button", { name: "Rotate Token" }),
    );
    const code = (await screen.findByText("NEW-TOKEN")).parentElement!;
    await user.click(within(code).getByRole("button", { name: "Copy" }));
    expect(await within(code).findByText("Copied!")).toBeVisible();
    await vi.advanceTimersByTimeAsync(2100);
    await waitFor(() => expect(within(code).queryByText("Copied!")).toBeNull());
    vi.useRealTimers();
  });
});
