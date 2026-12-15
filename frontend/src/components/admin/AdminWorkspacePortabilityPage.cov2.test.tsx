import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminWorkspacePortabilityPage } from "@/components/admin/AdminWorkspacePortabilityPage";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  list: vi.fn(),
  exp: vi.fn(),
  imp: vi.fn(),
  dl: vi.fn(),
}));

// The full export and import sections have their own tests; loading them here only adds
// unexecuted copies of those modules to the coverage merge.
vi.mock("@/components/admin/portability/PortabilitySectionsLazy", () => ({
  FullExportSection: () => null,
  OrgImportWizard: () => null,
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: m.role } },
  }),
}));
vi.mock("@/lib/api/workspace-portability", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/workspace-portability")>()),
  listWorkspacePortabilityJobs: (q: unknown) => m.list(q),
  createWorkspaceExport: (p: unknown) => m.exp(p),
  createWorkspaceImport: (p: unknown) => m.imp(p),
  downloadWorkspacePortabilityArtifact: (id: string) => m.dl(id),
}));

function job(over: Record<string, unknown> = {}) {
  return {
    job_id: "j1",
    organization_id: "o",
    created_by_user_id: "u",
    job_type: "export",
    status: "completed",
    requested_sections: ["collections"],
    parameters: {},
    artifact_filename: "a.json",
    artifact_mime_type: "application/json",
    artifact_size_bytes: 100,
    validation_errors: [],
    warnings: [],
    error_message: null,
    records_processed: 3,
    records_failed: 0,
    created_at: "2026-07-01T10:00:00Z",
    updated_at: "x",
    started_at: null,
    completed_at: null,
    expires_at: null,
    download_available: true,
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminWorkspacePortabilityPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.role = "admin";
  m.list.mockResolvedValue({ items: [job()], total: 1, limit: 25, offset: 0 });
});

describe("AdminWorkspacePortabilityPage cov2", () => {
  it("renders varied job rows with status styles, sizes and messages", async () => {
    m.list.mockResolvedValue({
      items: [
        job({
          job_id: "a",
          status: "failed",
          records_failed: 2,
          artifact_size_bytes: 5,
        }),
        job({
          job_id: "b",
          job_type: "import",
          status: "validation_failed",
          requested_sections: ["unknown_section", "api_metadata"],
          validation_errors: [{ message: "bad row" }],
          warnings: [{ message: "careful" }],
          artifact_filename: null,
          artifact_size_bytes: 2048,
          created_at: "not-a-date",
          download_available: false,
        }),
        job({
          job_id: "c",
          status: "expired",
          requested_sections: [],
          artifact_size_bytes: 3 * 1024 * 1024,
          created_at: null,
        }),
        job({ job_id: "d", status: "running", artifact_size_bytes: null }),
        job({
          job_id: "e",
          status: "validated",
          artifact_size_bytes: Number.NaN,
        }),
      ],
      total: 5,
      limit: 25,
      offset: 0,
    });
    renderPage();
    await screen.findByText("bad row");
    expect(screen.getByText("careful")).toBeInTheDocument();
    expect(screen.getByText("Failed")).toHaveClass("bg-rose-100");
    expect(screen.getByText("Validation failed")).toHaveClass("bg-rose-100");
    expect(screen.getByText("Expired")).toHaveClass("bg-slate-200");
    expect(screen.getByText("Running")).toHaveClass("bg-amber-100");
    expect(screen.getByText("Validated")).toHaveClass("bg-emerald-100");
    expect(
      screen.getByText("unknown section, API metadata"),
    ).toBeInTheDocument();
    expect(screen.getByText("5 B")).toBeInTheDocument();
    expect(screen.getByText("2.0 KB")).toBeInTheDocument();
    expect(screen.getByText("3.0 MB")).toBeInTheDocument();
    expect(screen.getByText("not-a-date")).toBeInTheDocument();
    expect(screen.getByText(/ \/ 2 failed/)).toBeInTheDocument();
    const downloads = screen.getAllByRole("button", { name: "Download" });
    expect(downloads[1]).toBeDisabled();
    expect(downloads[0]).toBeEnabled();
  });

  it("shows empty and error states and refreshes", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValueOnce({ items: [], total: 0, limit: 25, offset: 0 });
    renderPage();
    await screen.findByText("No portability jobs yet");
    m.list.mockRejectedValueOnce(new Error("down"));
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    await screen.findByText("Unable to load portability jobs");
    m.list.mockResolvedValue({
      items: [job()],
      total: 1,
      limit: 25,
      offset: 0,
    });
    await user.click(screen.getByRole("button", { name: /retry|try again/i }));
    await screen.findByText("a.json");
  });

  it("downloads artifacts under the job filename or a default name", async () => {
    const user = userEvent.setup();
    const create = vi.fn(() => "blob:z");
    const revoke = vi.fn();
    Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });
    const names: string[] = [];
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        names.push(this.download);
      });
    m.list.mockResolvedValue({
      items: [job(), job({ job_id: "j2", artifact_filename: null })],
      total: 2,
      limit: 25,
      offset: 0,
    });
    m.dl.mockResolvedValue(new Blob(["{}"]));
    renderPage();
    await screen.findByText("a.json");
    const buttons = screen.getAllByRole("button", { name: "Download" });
    await user.click(buttons[0]);
    await waitFor(() => expect(names).toHaveLength(1));
    await user.click(buttons[1]);
    await waitFor(() => expect(names).toHaveLength(2));
    expect(names).toEqual(["a.json", "rudix-portability-j2.json"]);
    expect(revoke).toHaveBeenCalledWith("blob:z");

    m.dl.mockRejectedValueOnce(new Error("download denied"));
    await user.click(buttons[0]);
    expect(await screen.findByText("download denied")).toBeInTheDocument();
    click.mockRestore();
  });

  it("validates export sections, row limits and export errors", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("a.json");
    const boxes = screen.getAllByRole("checkbox");
    for (const box of boxes.slice(0, -1)) {
      if ((box as HTMLInputElement).checked) await user.click(box);
    }
    await user.click(screen.getByRole("button", { name: "Create export job" }));
    expect(
      await screen.findByText("Select at least one export section."),
    ).toBeInTheDocument();
    expect(m.exp).not.toHaveBeenCalled();

    await user.click(boxes[0]);
    const rows = screen.getByRole("spinbutton");
    fireEvent.change(rows, { target: { value: "abc" } });
    expect(rows).toHaveValue(1);
    m.exp.mockRejectedValueOnce(new Error("quota exceeded"));
    await user.click(screen.getByRole("button", { name: "Create export job" }));
    expect(await screen.findByText("quota exceeded")).toBeInTheDocument();
    expect(m.exp).toHaveBeenCalledWith(
      expect.objectContaining({ max_rows_per_section: 1 }),
    );
    m.exp.mockReturnValue(new Promise(() => {}));
    await user.click(screen.getByRole("button", { name: "Create export job" }));
    expect(
      await screen.findByRole("button", { name: "Creating export..." }),
    ).toBeDisabled();
  });

  it("handles imports: non-object json, apply flag, API errors, pending", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("a.json");
    const submit = screen.getByRole("button", { name: "Validate import" });
    expect(submit).toBeDisabled();
    const area = screen.getByPlaceholderText(/schema_version/);
    fireEvent.change(area, { target: { value: "[1]" } });
    await user.click(submit);
    expect(
      await screen.findByText("Import artifact must be a JSON object."),
    ).toBeInTheDocument();
    fireEvent.change(area, { target: { value: "null" } });
    await user.click(submit);
    expect(m.imp).not.toHaveBeenCalled();

    fireEvent.change(area, { target: { value: '{"a":1}' } });
    const boxes = screen.getAllByRole("checkbox");
    await user.click(boxes[boxes.length - 1]);
    m.imp.mockRejectedValueOnce(new Error("import rejected"));
    await user.click(submit);
    expect(await screen.findByText("import rejected")).toBeInTheDocument();
    expect(m.imp).toHaveBeenCalledWith({ artifact: { a: 1 }, apply: true });

    m.imp.mockResolvedValueOnce(job({ job_type: "import" }));
    await user.click(submit);
    await waitFor(() =>
      expect(screen.queryByText("import rejected")).toBeNull(),
    );
    m.imp.mockReturnValue(new Promise(() => {}));
    await user.click(submit);
    expect(
      await screen.findByRole("button", { name: "Validating import..." }),
    ).toBeDisabled();
  });

  it("restricts members without fetching jobs", () => {
    m.role = "member";
    renderPage();
    expect(
      screen.getByText("Workspace portability restricted"),
    ).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
    expect(within(document.body).queryByText("Job status")).toBeNull();
  });
});
