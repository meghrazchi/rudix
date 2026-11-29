import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AccessDebuggerTab } from "@/components/admin/permissions/AccessDebuggerTab";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  explainDecision: vi.fn(),
}));

vi.mock("@/lib/api/conflicts", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/conflicts")>();
  return {
    ...actual,
    explainDecision: (params: unknown) => api.explainDecision(params),
  };
});

describe("AccessDebuggerTab inputs", () => {
  it("sends the chosen resource and action while showing progress", async () => {
    api.explainDecision.mockReturnValue(new Promise(() => undefined));
    renderWithProviders(<AccessDebuggerTab />);

    await userEvent.type(screen.getByLabelText(/Subject user ID/), "  user-7 ");
    await userEvent.selectOptions(
      screen.getByLabelText("Resource type"),
      "connector",
    );
    await userEvent.selectOptions(screen.getByLabelText("Action"), "sync");
    await userEvent.type(screen.getByLabelText(/Resource ID/), " conn-3 ");
    await userEvent.click(screen.getByRole("button", { name: "Check access" }));

    expect(
      await screen.findByRole("button", { name: "Checking…" }),
    ).toBeDisabled();
    expect(api.explainDecision).toHaveBeenCalledWith({
      subject_user_id: "user-7",
      resource_type: "connector",
      action: "sync",
      resource_id: "conn-3",
    });
  });
});
