import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { IngestionDefaultsSection } from "@/components/settings/organization/IngestionDefaultsSection";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  get: vi.fn(),
  update: vi.fn(),
  isMissing: vi.fn(),
}));
vi.mock("@/lib/api/organization", () => ({
  getIngestionDefaults: () => m.get(),
  updateIngestionDefaults: (body: unknown) => m.update(body),
  isOrganizationEndpointUnavailableError: (error: unknown) =>
    m.isMissing(error),
}));

const RULES = {
  allowed_file_types: ["pdf", "docx"],
  max_upload_size_mb: 50,
  max_page_count: null as number | null,
  duplicate_handling: "skip",
  auto_index: true,
  reindex_policy: "on_update",
  retry_policy: "once",
  default_metadata_tags: ["internal"],
};
const capabilities = (ingestionEnabled = true) => ({
  profileEnabled: true,
  settingsEnabled: true,
  ingestionEnabled,
  transferOwnershipEnabled: false,
  archiveEnabled: false,
  exportEnabled: false,
  deleteEnabled: false,
});
const show = (isAdmin = true, enabled = true) =>
  renderWithProviders(
    <IngestionDefaultsSection
      capabilities={capabilities(enabled)}
      isAdmin={isAdmin}
    />,
  );
const save = () => screen.getByRole("button", { name: "Save changes" });
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

beforeEach(() => {
  vi.resetAllMocks();
  m.isMissing.mockReturnValue(false);
  m.get.mockResolvedValue(RULES);
  m.update.mockImplementation(async (body: unknown) => body);
});

it("is for owners and admins", () => {
  show(false);
  expect(screen.getByText("Processing rules restricted")).toBeInTheDocument();
  expect(m.get).not.toHaveBeenCalled();
});

it("says when the rules are set for the installation", async () => {
  const { unmount } = show(true, false);
  expect(screen.getByText(/set for the whole installation/)).toBeVisible();
  expect(m.get).not.toHaveBeenCalled();
  unmount();
  m.isMissing.mockReturnValue(true);
  m.get.mockRejectedValue(apiError(404));
  show();
  expect(
    await screen.findByText(/set for the whole installation/),
  ).toBeVisible();
});

it("shows an error with retry", async () => {
  m.get.mockRejectedValueOnce(apiError(500, "Rules are down"));
  show();
  await screen.findByText("Rules are down");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByLabelText("Allowed file types")).toHaveValue(
    "pdf, docx",
  );
});

it("saves every rule", async () => {
  m.update.mockRejectedValueOnce(apiError(500, "Not saved"));
  show();
  await screen.findByLabelText("Allowed file types");
  expect(save()).toBeDisabled();
  type("Allowed file types", "pdf, , txt");
  type("Largest file (MB)", "");
  type("Most pages in one file", "300");
  type("When the same file comes again", "allow");
  type("Process again", "manual");
  type("After a failure", "never");
  type("Tags for every new file", "");
  fireEvent.click(
    screen.getByRole("checkbox", { name: "Make new files searchable at once" }),
  );
  await waitFor(() => expect(save()).toBeEnabled());
  fireEvent.click(save());
  expect(await screen.findByRole("alert")).toHaveTextContent("Not saved");
  fireEvent.click(save());
  expect(await screen.findByRole("status")).toHaveTextContent("Saved");
  expect(m.update).toHaveBeenLastCalledWith({
    allowed_file_types: ["pdf", "txt"],
    max_upload_size_mb: null,
    max_page_count: 300,
    duplicate_handling: "allow",
    auto_index: false,
    reindex_policy: "manual",
    retry_policy: "never",
    default_metadata_tags: [],
  });
});

it("refuses wrong limits and discards changes", async () => {
  show();
  const size = await screen.findByLabelText("Largest file (MB)");
  type("Largest file (MB)", "0");
  type("Most pages in one file", "-3");
  expect(await screen.findAllByText(/whole number from 1/)).toHaveLength(2);
  fireEvent.click(save());
  await waitFor(() => expect(size).toBeInvalid());
  expect(m.update).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));
  await waitFor(() => expect(size).toHaveValue("50"));
  expect(save()).toBeDisabled();
});
