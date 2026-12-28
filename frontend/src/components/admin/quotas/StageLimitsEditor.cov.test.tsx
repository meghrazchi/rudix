import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { StageLimitsEditor } from "@/components/admin/quotas/StageLimitsEditor";
import { renderWithProviders } from "@/test/render";

const mockApi = vi.hoisted(() => ({ updateStageLimits: vi.fn() }));

vi.mock("@/lib/api/quotas", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/api/quotas")>();
  return {
    ...original,
    updateStageLimits: (limits: unknown) => mockApi.updateStageLimits(limits),
  };
});

describe("StageLimitsEditor pending state", () => {
  beforeEach(() => {
    mockApi.updateStageLimits.mockReset();
  });

  it("shows that it is saving and disables the controls while saving", async () => {
    mockApi.updateStageLimits.mockReturnValue(new Promise(() => {}));
    renderWithProviders(<StageLimitsEditor stageLimits={null} canEdit />);
    await userEvent.click(
      screen.getByRole("button", { name: "Save stage limits" }),
    );
    const saving = screen.getByRole("button", { name: "Save stage limits" });
    await waitFor(() => expect(saving).toHaveAttribute("aria-busy", "true"));
    expect(saving).toBeDisabled();
    expect(mockApi.updateStageLimits).toHaveBeenCalledWith(null);
    for (const box of screen.getAllByRole("checkbox")) {
      expect(box).toBeDisabled();
    }
  });
});
