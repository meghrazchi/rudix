import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  getIngestionDefaults: vi.fn(),
  updateIngestionDefaults: vi.fn(),
}));

vi.mock("@/lib/api/organization", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/organization")>()),
  getIngestionDefaults: () => api.getIngestionDefaults(),
  updateIngestionDefaults: (...a: unknown[]) =>
    api.updateIngestionDefaults(...a),
}));

import { IngestionDefaultsSection } from "@/components/settings/organization/IngestionDefaultsSection";
import { getApiErrorMessage, normalizeApiError } from "@/lib/api/errors";
import type {
  IngestionDefaults,
  OrganizationCapabilities,
} from "@/lib/api/organization";
import { renderWithProviders } from "@/test/render";

const CAPABILITIES: OrganizationCapabilities = {
  profileEnabled: true,
  settingsEnabled: true,
  ingestionEnabled: true,
  transferOwnershipEnabled: false,
  archiveEnabled: false,
  exportEnabled: false,
  deleteEnabled: false,
};

const INGESTION: IngestionDefaults = {
  allowed_file_types: ["pdf"],
  max_upload_size_mb: null,
  max_page_count: null,
  duplicate_handling: "skip",
  auto_index: true,
  reindex_policy: "on_update",
  retry_policy: "once",
  default_metadata_tags: [],
};

function serverError() {
  return normalizeApiError({ status: 500, payload: {} });
}

/** Collects unhandled rejections raised while `run` executes. */
async function captureUnhandled(run: () => Promise<void>): Promise<unknown[]> {
  const previous = process.listeners("unhandledRejection");
  process.removeAllListeners("unhandledRejection");
  const seen: unknown[] = [];
  process.on("unhandledRejection", (reason) => {
    seen.push(reason);
  });
  try {
    await run();
    await new Promise((resolve) => setTimeout(resolve, 20));
  } finally {
    process.removeAllListeners("unhandledRejection");
    for (const listener of previous) {
      process.on("unhandledRejection", listener);
    }
  }
  return seen;
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  api.getIngestionDefaults.mockResolvedValue(INGESTION);
});

function renderIngestion() {
  return renderWithProviders(
    <IngestionDefaultsSection capabilities={CAPABILITIES} isAdmin />,
  );
}

const button = (name: string) => screen.getByRole("button", { name });

describe("IngestionDefaultsSection", () => {
  const save = "Save ingestion defaults";

  it("sends the auto-index toggle and numeric limits", async () => {
    api.updateIngestionDefaults.mockResolvedValue(INGESTION);
    renderIngestion();
    await screen.findByDisplayValue("pdf");
    fireEvent.change(screen.getByLabelText("Max Upload Size (MB)"), {
      target: { value: "25" },
    });
    fireEvent.click(
      screen.getByRole("switch", { name: "Auto-index on upload" }),
    );
    fireEvent.click(button(save));
    expect(
      await screen.findByText("Ingestion defaults saved."),
    ).toBeInTheDocument();
    expect(api.updateIngestionDefaults).toHaveBeenCalledWith({
      ...INGESTION,
      max_upload_size_mb: 25,
      auto_index: false,
    });
  });

  it("discards edits back to the loaded values", async () => {
    renderIngestion();
    const types = await screen.findByDisplayValue("pdf");
    fireEvent.change(types, { target: { value: "txt" } });
    fireEvent.click(button("Discard"));
    expect(types).toHaveValue("pdf");
    expect(api.updateIngestionDefaults).not.toHaveBeenCalled();
  });

  it("does not save values that fail validation", async () => {
    api.getIngestionDefaults.mockResolvedValue({
      ...INGESTION,
      duplicate_handling: "merge",
    });
    renderIngestion();
    await screen.findByDisplayValue("pdf");
    await act(async () => {
      fireEvent.click(button(save));
    });
    expect(api.updateIngestionDefaults).not.toHaveBeenCalled();
  });

  it("disables actions while saving and reports a failure", async () => {
    let reject: (error: unknown) => void = () => undefined;
    api.updateIngestionDefaults.mockReturnValue(
      new Promise((_resolve, rej) => {
        reject = rej;
      }),
    );
    renderIngestion();
    await screen.findByDisplayValue("pdf");
    const unhandled = await captureUnhandled(async () => {
      fireEvent.click(button(save));
      await waitFor(() => expect(button(save)).toHaveTextContent("Saving…"));
      expect(button("Discard")).toBeDisabled();
      reject(serverError());
      expect(
        await screen.findByText(getApiErrorMessage(serverError())),
      ).toBeInTheDocument();
    });
    expect(unhandled).toEqual([]);
  });

  it("retries a failed load", async () => {
    api.getIngestionDefaults.mockRejectedValueOnce(serverError());
    renderIngestion();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByDisplayValue("pdf")).toBeInTheDocument();
  });

  it("marks the section as deployment-controlled when disabled", () => {
    renderWithProviders(
      <IngestionDefaultsSection
        capabilities={{ ...CAPABILITIES, ingestionEnabled: false }}
        isAdmin
      />,
    );
    expect(screen.getByText("Deployment-controlled")).toBeInTheDocument();
    expect(api.getIngestionDefaults).not.toHaveBeenCalled();
  });
});
