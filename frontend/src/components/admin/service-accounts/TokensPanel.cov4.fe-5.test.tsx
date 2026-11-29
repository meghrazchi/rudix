import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { TokensPanel } from "./TokensPanel";
import type { ServiceAccount } from "@/lib/api/service-accounts";

const api = vi.hoisted(() => ({
  listTokens: vi.fn(),
  revokeToken: vi.fn(),
  rotateToken: vi.fn(),
}));

vi.mock("@/lib/api/service-accounts", () => ({
  ...api,
  VALID_ENVIRONMENTS: ["production", "sandbox"],
  VALID_SCOPES: ["documents:read"],
}));
vi.mock("@/lib/auth/use-step-up", () => ({
  useStepUp: () => ({
    runWithStepUp: <T,>(action: () => Promise<T>) => action(),
    stepUpDialog: null,
  }),
}));

const account = {
  id: "sa-1",
  name: "Nightly sync",
  environment: "sandbox",
  scopes: [],
  is_active: true,
} as unknown as ServiceAccount;

describe("TokensPanel revoke in flight", () => {
  it("locks both dialog buttons while the token is being revoked", async () => {
    api.listTokens.mockResolvedValue({
      items: [
        {
          id: "tok-1",
          name: "Primary",
          status: "active",
          token_prefix: "svc_abc",
          last_used_at: null,
        },
      ],
    });
    api.revokeToken.mockReturnValue(new Promise(() => undefined));
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <TokensPanel
          account={account}
          canManage
          onClose={vi.fn()}
          onIssue={vi.fn()}
          onNewToken={vi.fn()}
        />
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole("button", { name: "Revoke" }));
    fireEvent.click(screen.getByRole("button", { name: "Revoke token" }));

    expect(
      await screen.findByRole("button", { name: "Revoking…" }),
    ).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(api.revokeToken).toHaveBeenCalledWith("sa-1", "tok-1");
  });
});
