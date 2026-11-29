import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AdminApiKeysPage } from "@/components/admin/AdminApiKeysPage";

vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ hasPermission: () => true }),
}));
vi.mock("@/lib/auth/use-step-up", () => ({
  useStepUp: () => ({
    runWithStepUp: <T,>(fn: () => Promise<T>) => fn(),
    stepUpDialog: null,
  }),
}));
vi.mock("@/lib/api/api-keys", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/api-keys")>()),
  VALID_SCOPES: ["documents:read", "reports:export"],
  listApiKeys: vi.fn(async () => ({ items: [] })),
}));

describe("AdminApiKeysPage scope labels", () => {
  it("shows the raw scope when there is no translated label", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminApiKeysPage />
      </QueryClientProvider>,
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "+ Create key" }),
    );

    expect(
      screen.getByRole("checkbox", { name: "Documents — read" }),
    ).toBeInTheDocument();
    const unknown = screen.getByRole("checkbox", { name: "reports:export" });
    await userEvent.click(unknown);
    expect(unknown).toBeChecked();
  });
});
