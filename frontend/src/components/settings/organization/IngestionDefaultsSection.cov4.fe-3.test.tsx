import { onlineManager } from "@tanstack/react-query";
import { fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  getIngestionDefaults: vi.fn(),
}));

vi.mock("@/lib/api/organization", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/organization")>()),
  getIngestionDefaults: () => api.getIngestionDefaults(),
}));

import { IngestionDefaultsSection } from "@/components/settings/organization/IngestionDefaultsSection";
import { renderWithProviders } from "@/test/render";

afterEach(() => {
  onlineManager.setOnline(true);
});

describe("IngestionDefaultsSection before anything was loaded", () => {
  it("discards edits back to the built-in defaults while offline", () => {
    onlineManager.setOnline(false);
    renderWithProviders(
      <IngestionDefaultsSection
        capabilities={{
          profileEnabled: true,
          settingsEnabled: true,
          ingestionEnabled: true,
          transferOwnershipEnabled: false,
          archiveEnabled: false,
          exportEnabled: false,
          deleteEnabled: false,
        }}
        isAdmin
      />,
    );
    const fileTypes = screen.getByLabelText("Allowed File Types");
    fireEvent.change(fileTypes, { target: { value: "pdf" } });

    fireEvent.click(screen.getByRole("button", { name: "Discard" }));

    expect(fileTypes).toHaveValue("");
    expect(api.getIngestionDefaults).not.toHaveBeenCalled();
  });
});
