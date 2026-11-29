import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AdminSSOPage } from "@/components/admin/AdminSSOPage";

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "owner" } },
  }),
}));
vi.mock("@/lib/auth/use-step-up", () => ({
  useStepUp: () => ({
    runWithStepUp: <T,>(fn: () => Promise<T>) => fn(),
    stepUpDialog: null,
  }),
}));
vi.mock("@/lib/api/sso", () => ({
  getSSOConfig: vi.fn(async () => ({
    id: "c",
    organization_id: "o",
    sso_type: "saml",
    domain: "acme.com",
    enabled: true,
    idp_metadata_url: null,
    sp_entity_id: "sp-ent",
    sp_acs_url: "sp-acs",
    idp_entity_id: null,
    idp_sso_url: null,
    attribute_mapping: {},
    last_test_at: null,
    last_test_result: null,
    created_at: "x",
    updated_at: "x",
    certificate_status: "invalid",
    certificate_count: 0,
    signature_required: true,
  })),
  upsertSSOConfig: vi.fn(),
  deleteSSOConfig: vi.fn(),
  testSSOConnection: vi.fn(),
}));

describe("AdminSSOPage copy feedback", () => {
  it("returns the button label to Copy after a moment", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminSSOPage />
      </QueryClientProvider>,
    );
    await screen.findByText("sp-ent");
    fireEvent.click(screen.getAllByRole("button", { name: "Copy" })[0]);
    expect(writeText).toHaveBeenCalledWith("sp-ent");
    await screen.findByRole("button", { name: "Copied" });
    await vi.waitFor(
      () => expect(screen.queryByRole("button", { name: "Copied" })).toBeNull(),
      { timeout: 3000 },
    );
  });
});
