import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AccountFormPanel } from "@/components/admin/service-accounts/AccountFormPanel";
import {
  updateServiceAccount,
  type ServiceAccount,
} from "@/lib/api/service-accounts";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/service-accounts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/service-accounts")>()),
  createServiceAccount: vi.fn(),
  updateServiceAccount: vi.fn(),
}));

describe("AccountFormPanel edit", () => {
  it("sends a blank description as null", async () => {
    const account = {
      id: "svc-1",
      name: "CI pipeline",
      description: "Old text",
      environment: "staging",
      scopes: [],
    } as unknown as ServiceAccount;
    vi.mocked(updateServiceAccount).mockResolvedValue(account);
    const onSaved = vi.fn();
    renderWithProviders(
      <AccountFormPanel
        mode="edit"
        existing={account}
        onClose={vi.fn()}
        onSaved={onSaved}
      />,
    );

    fireEvent.change(screen.getByPlaceholderText("Optional description"), {
      target: { value: "   " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(account));
    expect(updateServiceAccount).toHaveBeenCalledWith("svc-1", {
      name: "CI pipeline",
      description: null,
      environment: "staging",
    });
  });
});
