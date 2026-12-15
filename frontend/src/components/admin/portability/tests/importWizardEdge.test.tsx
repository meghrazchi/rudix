import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  apiError,
  jobList,
  makeJob,
} from "@/components/admin/portability/tests/helpers";
import {
  importJob,
  renderWizard,
  report,
  view,
} from "@/components/admin/portability/tests/importFixtures";

const state = vi.hoisted(() => ({ allowed: true }));
const api = vi.hoisted(() => ({
  listOrgPortabilityJobs: vi.fn(),
  probeImportApiEnabled: vi.fn(),
  getImportJob: vi.fn(),
  validateImport: vi.fn(),
  applyImport: vi.fn(),
  cancelPortabilityJob: vi.fn(),
  uploadImportArchive: vi.fn(),
}));

vi.mock("@/lib/use-permissions", () => ({
  useEffectivePermissions: () => ({
    hasAllPermissions: () => state.allowed,
    isLoading: false,
  }),
}));
vi.mock("@/lib/api/org-portability", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/org-portability")>()),
  listOrgPortabilityJobs: api.listOrgPortabilityJobs,
  probeImportApiEnabled: api.probeImportApiEnabled,
  getImportJob: api.getImportJob,
  validateImport: api.validateImport,
  applyImport: api.applyImport,
  cancelPortabilityJob: api.cancelPortabilityJob,
}));
vi.mock("@/lib/api/org-import-upload", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/org-import-upload")>()),
  uploadImportArchive: api.uploadImportArchive,
}));

beforeEach(() => {
  vi.clearAllMocks();
  state.allowed = true;
  api.probeImportApiEnabled.mockResolvedValue(true);
  api.listOrgPortabilityJobs.mockResolvedValue(jobList());
  api.getImportJob.mockResolvedValue(view());
  api.validateImport.mockResolvedValue(makeJob());
  api.applyImport.mockResolvedValue(makeJob());
  api.cancelPortabilityJob.mockResolvedValue(makeJob());
});
describe("edge cases", () => {
  it("retries a failed import view and keeps the wizard usable", async () => {
    const user = userEvent.setup();
    api.listOrgPortabilityJobs.mockResolvedValue(jobList(importJob()));
    api.getImportJob.mockRejectedValueOnce(apiError(500, "boom"));
    renderWizard();
    await screen.findByText("Unable to load the import");
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "queued", stage: "upload" } }),
    );
    await user.click(screen.getByRole("button", { name: /retry/i }));
    expect(
      await screen.findByLabelText(/^Archive passphrase/),
    ).toBeInTheDocument();
  });

  it("shows validation errors from the passphrase step, empty submit and pending", async () => {
    const user = userEvent.setup();
    api.listOrgPortabilityJobs.mockResolvedValue(jobList(importJob()));
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "queued", stage: "upload" } }),
    );
    api.validateImport.mockReturnValue(new Promise(() => undefined));
    renderWizard();
    await user.click(
      await screen.findByRole("button", { name: "Validate archive" }),
    );
    expect(
      await screen.findByText("Enter the passphrase."),
    ).toBeInTheDocument();
    await user.type(screen.getByLabelText(/^Archive passphrase/), "pw");
    await user.click(screen.getByRole("button", { name: "Validate archive" }));
    expect(
      await screen.findByRole("button", { name: "Starting validation..." }),
    ).toBeDisabled();
  });

  it("keeps the passphrase step usable after a 429", async () => {
    const user = userEvent.setup();
    api.listOrgPortabilityJobs.mockResolvedValue(jobList(importJob()));
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "queued", stage: "upload" } }),
    );
    api.validateImport.mockRejectedValue(
      apiError(429, "rate_limited", null, "req-1"),
    );
    renderWizard();
    await user.type(await screen.findByLabelText(/^Archive passphrase/), "pw");
    await user.click(screen.getByRole("button", { name: "Validate archive" }));
    expect(await screen.findByText(/Too many requests/)).toBeInTheDocument();
    expect(screen.getByText("Request ID: req-1")).toBeInTheDocument();
  });

  it("handles an empty mapping selection, the apply error list and the pending label", async () => {
    const user = userEvent.setup();
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(importJob({ status: "validated" })),
    );
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "validated" }, report }),
    );
    api.applyImport.mockReturnValue(new Promise(() => undefined));
    renderWizard();
    const mapping = await screen.findByLabelText(/Member mapping file/);
    await user.upload(mapping, new File(["{}"], "m.json"));
    fireEvent.change(mapping, { target: { files: [] } });
    await user.type(screen.getByLabelText(/^Archive passphrase/), "pw");
    await user.click(
      screen.getByRole("button", { name: "Import into a new organization" }),
    );
    expect(
      await screen.findByRole("button", { name: "Starting import..." }),
    ).toBeDisabled();
    expect(api.applyImport).toHaveBeenCalledWith(
      "imp-1",
      expect.objectContaining({ mapping: null, allow_existing: [] }),
    );
  });

  it("renders a sparse report", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(importJob({ status: "validated" })),
    );
    api.getImportJob.mockResolvedValue(
      view({
        job: { status: "validated" },
        report: {
          ok: true,
          archive: {
            format_version: null,
            exported_at: null,
            total_rows: 0,
            partial: false,
          },
          errors: [],
          warnings: [],
          infos: [],
          plan: {
            id_mode: "preserve",
            organization: {
              name: null,
              slug: null,
              slug_conflict: true,
              suggested_slug: null,
              domains: [],
              domain_conflict_count: 0,
            },
            tables: [],
            embedding: {
              decision: "reuse",
              reason: "",
              vector_points: 0,
              chunks_to_embed: 0,
            },
            identity: { users_in_archive: 0, matched: 0, to_create: 0 },
            follow_ups: [],
          },
        },
      }),
    );
    renderWizard();
    expect(await screen.findByText("Kept as exported")).toBeInTheDocument();
    expect(screen.getByText("Reused")).toBeInTheDocument();
    expect(
      screen.getByText('The address "" is already taken.'),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Unknown").length).toBeGreaterThanOrEqual(3);
  });

  it("renders a slug conflict without a slug and a report without a plan or follow-ups", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(importJob({ status: "validated" })),
    );
    api.getImportJob.mockResolvedValue(
      view({
        job: { status: "validated" },
        report: {
          ...report,
          plan: {
            ...report.plan,
            organization: {
              ...report.plan.organization,
              slug: null,
              suggested_slug: "x-2",
            },
            follow_ups: [],
          },
        },
      }),
    );
    renderWizard();
    expect(
      await screen.findByText(/Suggested address: x-2/),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Actions needed after the import"),
    ).not.toBeInTheDocument();
  });

  it("keeps no passphrase in the mutation cache and clears the field", async () => {
    const user = userEvent.setup();
    api.listOrgPortabilityJobs.mockResolvedValue(jobList(importJob()));
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "queued", stage: "upload" } }),
    );
    api.validateImport.mockRejectedValue(
      apiError(409, "import_not_validatable"),
    );
    const { client } = renderWizard();
    await user.type(
      await screen.findByLabelText(/^Archive passphrase/),
      "secret-pass",
    );
    await user.click(screen.getByRole("button", { name: "Validate archive" }));
    expect(await screen.findByText(/cannot be validated/)).toBeInTheDocument();
    await waitFor(() =>
      expect(JSON.stringify(client.getMutationCache().getAll())).not.toContain(
        "secret-pass",
      ),
    );
    expect(screen.getByLabelText(/^Archive passphrase/)).toHaveValue("");
  });
});
