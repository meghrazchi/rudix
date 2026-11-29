import { onlineManager } from "@tanstack/react-query";
import { act, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ConflictDrawer } from "@/components/admin/permissions/ConflictDrawer";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  getConflict: vi.fn(),
  updateConflictStatus: vi.fn(),
}));

vi.mock("@/lib/api/conflicts", () => api);

afterEach(() => {
  onlineManager.setOnline(true);
});

describe("ConflictDrawer while offline", () => {
  it("shows only its header until the conflict can be fetched", async () => {
    api.getConflict.mockResolvedValue({
      conflict_type: "grant_deny_overlap",
      conflict_summary: null,
      severity: "info",
      status: "resolved",
      subject_value: "user-1",
      resource_type: "document",
      resource_id: null,
      action: "read",
      detected_at: "2026-06-01T00:00:00Z",
      grant_id: null,
      deny_id: null,
      remediation: [],
    });
    onlineManager.setOnline(false);
    renderWithProviders(
      <ConflictDrawer conflictId="conflict-1" onClose={vi.fn()} canManage />,
    );

    expect(screen.getByText("Conflict Detail")).toBeInTheDocument();
    expect(screen.queryByText("grant deny overlap")).not.toBeInTheDocument();
    expect(api.getConflict).not.toHaveBeenCalled();

    act(() => onlineManager.setOnline(true));

    expect(await screen.findByText("grant deny overlap")).toBeInTheDocument();
    expect(api.getConflict).toHaveBeenCalledWith("conflict-1");
  });
});
