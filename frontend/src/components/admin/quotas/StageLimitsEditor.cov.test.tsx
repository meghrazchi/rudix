import { screen } from "@testing-library/react";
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

  it("shows the saving label and disables the controls while saving", async () => {
    mockApi.updateStageLimits.mockReturnValue(new Promise(() => {}));
    renderWithProviders(<StageLimitsEditor stageLimits={null} canEdit />);
    await userEvent.click(
      screen.getByRole("button", { name: "Save stage limits" }),
    );
    const saving = await screen.findByRole("button", { name: "Saving…" });
    expect(saving).toBeDisabled();
    expect(mockApi.updateStageLimits).toHaveBeenCalledWith(null);
    for (const box of screen.getAllByRole("checkbox")) {
      expect(box).toBeDisabled();
    }
  });
});
