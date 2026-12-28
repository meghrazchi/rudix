import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminWorkspacePortabilityPage } from "@/components/admin/AdminWorkspacePortabilityPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  role: "admin" as string | undefined,
  list: vi.fn(),
  createExport: vi.fn(),
  createImport: vi.fn(),
  download: vi.fn(),
}));
// The full export and import have their own tests; loading them here only adds
// unexecuted copies of those modules to the coverage merge.
vi.mock("@/components/admin/portability/PortabilitySectionsLazy", () => ({
  FullExportSection: () => null,
  OrgImportWizard: () => null,
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { session: m.role ? { role: m.role } : null },
  }),
}));
vi.mock("@/lib/api/workspace-portability", async (original) => {
  const { DEFAULT_WORKSPACE_EXPORT_SECTIONS } =
    await original<typeof import("@/lib/api/workspace-portability")>();
  return {
    DEFAULT_WORKSPACE_EXPORT_SECTIONS,
    listWorkspacePortabilityJobs: () => m.list(),
    createWorkspaceExport: (payload: unknown) => m.createExport(payload),
    createWorkspaceImport: (payload: unknown) => m.createImport(payload),
    downloadWorkspacePortabilityArtifact: (id: string) => m.download(id),
  };
});

const job = (over: Record<string, unknown> = {}) => ({
  job_id: "j1",
  job_type: "export",
  status: "completed",
  requested_sections: ["collections", "new_part"],
  artifact_filename: "export.json",
  artifact_size_bytes: 2048,
  validation_errors: [],
  warnings: [],
  records_processed: 4,
  records_failed: 0,
  created_at: "2026-07-01T10:00:00Z",
  download_available: true,
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const open = async () => {
  renderWithProviders(
    <AdminWorkspacePortabilityPage>
      <p>more</p>
    </AdminWorkspacePortabilityPage>,
  );
  await screen.findByRole("table");
};
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

beforeEach(() => {
  vi.resetAllMocks();
  m.role = "admin";
  m.list.mockResolvedValue({ items: [job()], total: 1 });
});
afterEach(() => vi.unstubAllGlobals());

describe("AdminWorkspacePortabilityPage", () => {
  it("is closed to other roles", () => {
    m.role = undefined;
    renderWithProviders(<AdminWorkspacePortabilityPage />);
    expect(
      screen.getByText("Workspace portability restricted"),
    ).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("lists past exports and imports with their problems", async () => {
    m.list.mockResolvedValue({
      items: [
        job(),
        job({
          job_id: "j2",
          job_type: "import",
          status: "validation_failed",
          requested_sections: [],
          validation_errors: [{ message: "Wrong version" }],
          warnings: [{ message: "Skipped one" }],
          artifact_size_bytes: null,
          records_failed: 3,
          download_available: false,
        }),
      ],
      total: 2,
    });
    await open();
    expect(await screen.findByText("Collections, new part")).toBeVisible();
    expect(screen.getByText("Validation failed")).toBeInTheDocument();
    expect(screen.getByText("Wrong version")).toBeInTheDocument();
    expect(screen.getByText(/3 failed/)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Download" })).toHaveLength(1);
    expect(screen.getByText("more")).toBeInTheDocument();
    press("Columns");
    fireEvent.click(screen.getByLabelText("Size"));
    expect(screen.getByText("2.0 KB")).toBeInTheDocument();
  });

  it("shows an empty list and a load error with retry", async () => {
    m.list.mockRejectedValueOnce(apiError(500));
    renderWithProviders(<AdminWorkspacePortabilityPage />);
    m.list.mockResolvedValue({ items: [], total: 0 });
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(
      await screen.findByText("No exports or imports yet"),
    ).toBeInTheDocument();
  });

  it("exports chosen parts and shows a refusal in the form", async () => {
    await open();
    press("Export settings");
    screen
      .getAllByRole("checkbox")
      .forEach((checkbox) => fireEvent.click(checkbox));
    expect(screen.getByText("Choose at least one part.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export" })).toBeDisabled();
    fireEvent.click(screen.getByLabelText("Collections"));
    type("Most entries per part", "0");
    expect(screen.getByText(/whole number from 1/)).toBeInTheDocument();
    type("Most entries per part", "20");
    m.createExport.mockRejectedValueOnce(apiError(409, "Already running"));
    press("Export");
    expect(await screen.findByText("Already running")).toBeInTheDocument();
    m.createExport.mockResolvedValue(job());
    press("Export");
    await closed();
    expect(m.createExport).toHaveBeenLastCalledWith({
      sections: ["collections"],
      max_rows_per_section: 20,
    });
    press("Export settings");
    press("Cancel");
    await closed();
  });

  it("checks the pasted file before it asks the server", async () => {
    await open();
    press("Import settings");
    expect(screen.getByRole("button", { name: "Check file" })).toBeDisabled();
    for (const wrong of ["{bad", "[1]", "null", "1"]) {
      type("Content of the export file", wrong);
      press("Check file");
      expect(
        screen.getByText("This is not the content of an export file."),
      ).toBeInTheDocument();
    }
    expect(m.createImport).not.toHaveBeenCalled();
    type("Content of the export file", '{"a":1}');
    fireEvent.click(screen.getByLabelText("Also create the entries"));
    m.createImport.mockRejectedValueOnce(apiError(422, "Wrong version"));
    press("Check and import");
    expect(await screen.findByText("Wrong version")).toBeInTheDocument();
    m.createImport.mockResolvedValue(job());
    press("Check and import");
    await closed();
    expect(m.createImport).toHaveBeenLastCalledWith({
      artifact: { a: 1 },
      apply: true,
    });
    press("Import settings");
    press("Cancel");
    await closed();
  });

  it("downloads a file and shows a failed download", async () => {
    const createObjectURL = vi.fn(() => "blob:x");
    vi.stubGlobal(
      "URL",
      Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }),
    );
    const names: string[] = [];
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        names.push(this.download);
      });
    m.list.mockResolvedValue({
      items: [job(), job({ job_id: "j2", artifact_filename: null })],
      total: 2,
    });
    m.download.mockRejectedValueOnce(apiError(500, "File is gone"));
    await open();
    const buttons = () => screen.findAllByRole("button", { name: "Download" });
    fireEvent.click((await buttons())[0]);
    expect(await screen.findByText("File is gone")).toBeInTheDocument();
    press("Dismiss");
    await waitFor(() => expect(screen.queryByText("File is gone")).toBeNull());
    m.download.mockResolvedValue(new Blob(["{}"]));
    fireEvent.click((await buttons())[0]);
    await waitFor(() => expect(names).toHaveLength(1));
    fireEvent.click((await buttons())[1]);
    await waitFor(() =>
      expect(names).toEqual(["export.json", "rudix-portability-j2.json"]),
    );
    click.mockRestore();
  });
});
