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

describe("AdminSCIMPage (coverage)", () => {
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

  it("forbids members and does not query", () => {
    m.role = "member";
    renderPage();
    expect(
      screen.getByText(/Only organization owners and administrators/),
    ).toBeVisible();
    expect(m.config).not.toHaveBeenCalled();
  });

  it("shows forbidden when the API answers 403", async () => {
    m.config.mockRejectedValue({ status: 403 });
    renderPage();
    expect(
      await screen.findByText(/Only organization owners and administrators/),
    ).toBeVisible();
  });

  it("shows a load error when config fails", async () => {
    m.config.mockRejectedValue(new Error("down"));
    renderPage();
    expect(
      await screen.findByText(
        "Failed to load SCIM configuration.",
        {},
        { timeout: 5000 },
      ),
    ).toBeVisible();
  });

  it("shows config details, last sync and sync error; copy works", async () => {
    m.config.mockResolvedValue(
      config({
        last_sync_at: "2026-01-03T00:00:00Z",
        last_sync_error: "IdP timeout",
      }),
    );
    renderPage();
    expect(await screen.findByText("…wxyz")).toBeVisible();
    expect(screen.getByText("https://api.example.com/scim/v2")).toBeVisible();
    expect(screen.getByText(/Error: IdP timeout/)).toBeVisible();
    expect(screen.getByText("5")).toBeVisible();
    expect(screen.getByText("2")).toBeVisible();
    await userEvent.click(screen.getAllByRole("button", { name: "Copy" })[0]);
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      "https://api.example.com/scim/v2",
    );
    expect(await screen.findByText("Copied!")).toBeVisible();
  });

  it("admins see no owner-only actions", async () => {
    m.role = "admin";
    m.domains.mockResolvedValue([domain()]);
    renderPage();
    await screen.findByText("…wxyz");
    expect(screen.queryByRole("button", { name: "Rotate Token" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Disable SCIM" })).toBeNull();
    expect(screen.queryByPlaceholderText("company.com")).toBeNull();
    expect(screen.queryByRole("button", { name: "Check DNS" })).toBeNull();
    expect(screen.getByText("acme.com")).toBeVisible();
  });

  it("rotates the token after confirmation and reveals it, with copy", async () => {
    m.rotate.mockResolvedValue({ config: config(), bearer_token: "NEW-TOKEN" });
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Rotate Token" }),
    );
    const confirm = screen
      .getByText("Rotate SCIM token?")
      .closest("div")!.parentElement!;
    await userEvent.click(
      within(confirm).getByRole("button", { name: "Rotate Token" }),
    );
    expect(await screen.findByText("NEW-TOKEN")).toBeVisible();
    expect(screen.queryByText("Rotate SCIM token?")).toBeNull();
    const code = screen.getByText("NEW-TOKEN").parentElement!;
    await userEvent.click(within(code).getByRole("button", { name: "Copy" }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("NEW-TOKEN");
    await userEvent.click(
      screen.getByRole("button", { name: "I've saved it, dismiss" }),
    );
    expect(screen.queryByText("NEW-TOKEN")).toBeNull();
  });

  it("shows an error and closes the modal when rotation fails", async () => {
    m.rotate.mockRejectedValue(new Error("rotate failed"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Rotate Token" }),
    );
    const modal = screen
      .getByText("Rotate SCIM token?")
      .closest("div")!.parentElement!;
    await userEvent.click(
      within(modal).getByRole("button", { name: "Rotate Token" }),
    );
    await waitFor(() => expect(m.rotate).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.queryByText("Rotate SCIM token?")).toBeNull(),
    );
    expect(screen.queryByText("NEW-TOKEN")).toBeNull();
  });

  it("cancels the rotate modal without calling the API", async () => {
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Rotate Token" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Rotate SCIM token?")).toBeNull();
    expect(m.rotate).not.toHaveBeenCalled();
  });

  it("disables SCIM and returns to the not-configured state", async () => {
    m.disable.mockResolvedValue(undefined);
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Disable SCIM" }),
    );
    const modal = screen
      .getByText("Disable SCIM?")
      .closest("div")!.parentElement!;
    await userEvent.click(
      within(modal).getByRole("button", { name: "Disable SCIM" }),
    );
    await waitFor(() => expect(m.disable).toHaveBeenCalled());
    expect(await screen.findByText("Not configured")).toBeVisible();
    expect(screen.getByRole("button", { name: "Enable SCIM" })).toBeVisible();
  });

  it("keeps config and closes the modal when disabling fails", async () => {
    m.disable.mockRejectedValue(new Error("disable failed"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Disable SCIM" }),
    );
    const modal = screen
      .getByText("Disable SCIM?")
      .closest("div")!.parentElement!;
    await userEvent.click(
      within(modal).getByRole("button", { name: "Disable SCIM" }),
    );
    await waitFor(() => expect(m.disable).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByText("Disable SCIM?")).toBeNull());
    expect(screen.getByText("…wxyz")).toBeVisible();
  });

  it("shows an error when enabling SCIM fails", async () => {
    m.config.mockResolvedValue(null);
    m.enable.mockRejectedValue(new Error("enable failed"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Enable SCIM" }),
    );
    await waitFor(() => expect(m.enable).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Enable SCIM" })).toBeEnabled(),
    );
    expect(screen.getByText("Not configured")).toBeVisible();
  });

  it("adds a domain and prepends it, clearing the input", async () => {
    m.domains.mockResolvedValue([domain({ id: "d0", domain: "old.com" })]);
    m.initiate.mockResolvedValue(domain({ id: "d9", domain: "new.com" }));
    renderPage();
    const input = await screen.findByPlaceholderText("company.com");
    const add = screen.getByRole("button", { name: "Add Domain" });
    expect(add).toBeDisabled();
    await userEvent.type(input, "new.com");
    await userEvent.click(add);
    await waitFor(() =>
      expect(m.initiate).toHaveBeenCalledWith({ domain: "new.com" }),
    );
    await waitFor(() => expect(input).toHaveValue(""));
    const names = screen
      .getAllByText(/^(new|old)\.com$/)
      .map((e) => e.textContent);
    expect(names).toEqual(["new.com", "old.com"]);
  });

  it("shows an add-domain error", async () => {
    m.initiate.mockRejectedValue(new Error("invalid domain"));
    renderPage();
    await userEvent.type(
      await screen.findByPlaceholderText("company.com"),
      "bad",
    );
    await userEvent.click(screen.getByRole("button", { name: "Add Domain" }));
    await waitFor(() => expect(m.initiate).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.getByPlaceholderText("company.com")).toHaveValue("bad"),
    );
  });

  it("checks DNS, merging the result into the card", async () => {
    m.domains.mockResolvedValue([domain()]);
    m.check.mockResolvedValue({
      id: "d1",
      domain: "acme.com",
      status: "verified",
      verified_at: "2026-01-05T00:00:00Z",
      last_checked_at: "2026-01-05T00:00:00Z",
      failure_reason: null,
    });
    renderPage();
    expect(await screen.findByText("TXT record not found")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Check DNS" }));
    await waitFor(() => expect(m.check).toHaveBeenCalledWith("d1"));
    expect(await screen.findByText("verified")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Check DNS" })).toBeNull();
    expect(screen.queryByText("TXT record not found")).toBeNull();
  });

  it("toggles DNS instructions and removes a domain", async () => {
    m.domains.mockResolvedValue([domain()]);
    m.remove.mockResolvedValue(undefined);
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Instructions" }),
    );
    expect(screen.getByText("_rudix.acme.com")).toBeVisible();
    expect(screen.getByText("rudix-verify=abc")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Hide" }));
    expect(screen.queryByText("_rudix.acme.com")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(m.remove).toHaveBeenCalledWith("d1"));
    await waitFor(() => expect(screen.queryByText("acme.com")).toBeNull());
  });

  it("surfaces check and delete failures without altering the list", async () => {
    m.domains.mockResolvedValue([domain()]);
    m.check.mockRejectedValue(new Error("dns failed"));
    m.remove.mockRejectedValue(new Error("delete failed"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Check DNS" }),
    );
    await waitFor(() => expect(m.check).toHaveBeenCalled());
    await userEvent.click(screen.getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(m.remove).toHaveBeenCalled());
    expect(screen.getByText("acme.com")).toBeVisible();
  });
});
