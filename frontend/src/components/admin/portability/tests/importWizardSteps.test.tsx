import { screen, waitFor } from "@testing-library/react";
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
describe("later steps", () => {
  beforeEach(() => {
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(importJob({ status: "validated" })),
    );
  });

  it("shows the validation report and applies with options", async () => {
    const user = userEvent.setup();
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "validated", stage: "planned" }, report }),
    );
    renderWizard();
    expect(
      await screen.findByText("The archive passed validation."),
    ).toBeInTheDocument();
    expect(screen.getByText("Reassigned")).toBeInTheDocument();
    expect(screen.getByText(/Rebuilt - model differs/)).toBeInTheDocument();
    expect(
      screen.getByText("3 in archive, 1 matched, 2 new"),
    ).toBeInTheDocument();
    expect(screen.getByText(/Suggested address: acme-2/)).toBeInTheDocument();
    expect(screen.getByText("Bad thing", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("Careful", { exact: false })).toBeInTheDocument();
    expect(screen.getByText("FYI", { exact: false })).toBeInTheDocument();
    expect(
      screen.getByText("Share links get new tokens. (1)"),
    ).toBeInTheDocument();
    expect(screen.getByText("documents")).toBeInTheDocument();

    const mapping = new File(
      [JSON.stringify({ members: { "a@x.co": null }, reassign_to: "b@x.co" })],
      "map.json",
      {
        type: "application/json",
      },
    );
    await user.type(screen.getByLabelText("Archive passphrase"), "pw-secret");
    await user.upload(screen.getByLabelText(/Member mapping file/), mapping);
    await user.type(
      screen.getByLabelText(/Existing accounts to add/),
      "a@x.co, b@x.co\nc@x.co",
    );
    await user.click(
      screen.getByLabelText("Send set-password emails to new members"),
    );
    await user.click(
      screen.getByRole("button", { name: "Import into a new organization" }),
    );
    await waitFor(() => expect(api.applyImport).toHaveBeenCalled());
    expect(api.applyImport).toHaveBeenCalledWith("imp-1", {
      passphrase: "pw-secret",
      mapping: { members: { "a@x.co": null }, reassign_to: "b@x.co" },
      allow_existing: ["a@x.co", "b@x.co", "c@x.co"],
      send_set_password_emails: true,
    });
    await waitFor(() =>
      expect(screen.getByLabelText("Archive passphrase")).toHaveValue(""),
    );
  });

  it("validates the apply form and rejects a bad mapping file", async () => {
    const user = userEvent.setup();
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "validated" }, report }),
    );
    renderWizard();
    await user.click(
      await screen.findByRole("button", {
        name: "Import into a new organization",
      }),
    );
    expect(
      await screen.findByText("Enter the passphrase."),
    ).toBeInTheDocument();
    await user.type(screen.getByLabelText(/^Archive passphrase/), "pw");
    await user.type(
      screen.getByLabelText(/Existing accounts to add/),
      "not-an-email",
    );
    await user.click(
      screen.getByRole("button", { name: "Import into a new organization" }),
    );
    expect(
      await screen.findByText("One of the email addresses is not valid."),
    ).toBeInTheDocument();
    await user.clear(screen.getByLabelText(/Existing accounts to add/));
    await user.upload(
      screen.getByLabelText(/Member mapping file/),
      new File(["{nope"], "m.json"),
    );
    await user.click(
      screen.getByRole("button", { name: "Import into a new organization" }),
    );
    expect(
      await screen.findByText(/not valid JSON in the expected format/),
    ).toBeInTheDocument();
    await user.upload(
      screen.getByLabelText(/Member mapping file/),
      new File(['{"members": 5}'], "m.json"),
    );
    await user.click(
      screen.getByRole("button", { name: "Import into a new organization" }),
    );
    expect(
      await screen.findByText(/not valid JSON in the expected format/),
    ).toBeInTheDocument();
    expect(api.applyImport).not.toHaveBeenCalled();
  });

  it("shows apply errors and a 429", async () => {
    const user = userEvent.setup();
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "validated" }, report }),
    );
    api.applyImport.mockRejectedValue(
      apiError(422, "mapping_invalid", null, "req-3"),
    );
    renderWizard();
    await user.type(await screen.findByLabelText("Archive passphrase"), "pw");
    await user.click(
      screen.getByRole("button", { name: "Import into a new organization" }),
    );
    expect(
      await screen.findByText(/member mapping file is not valid/),
    ).toBeInTheDocument();
    expect(screen.getByText("Request ID: req-3")).toBeInTheDocument();
    api.applyImport.mockRejectedValue(apiError(429, "rate_limited"));
    await user.type(screen.getByLabelText("Archive passphrase"), "pw");
    await user.click(
      screen.getByRole("button", { name: "Import into a new organization" }),
    );
    expect(await screen.findByText(/Too many requests/)).toBeInTheDocument();
  });

  it("asks for the passphrase again after a failed validation and can start over", async () => {
    const user = userEvent.setup();
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(importJob({ status: "validation_failed" })),
    );
    api.getImportJob.mockResolvedValue(
      view({
        job: { status: "validation_failed" },
        report: { ...report, ok: false, plan: null },
      }),
    );
    renderWizard();
    expect(
      await screen.findByText("The archive did not pass validation."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Reassigned")).not.toBeInTheDocument();
    api.validateImport.mockRejectedValue(
      apiError(409, "import_not_validatable"),
    );
    await user.type(screen.getByLabelText("Archive passphrase"), "pw");
    await user.click(screen.getByRole("button", { name: "Validate archive" }));
    expect(
      await screen.findByText(/cannot be validated in its current state/),
    ).toBeInTheDocument();
    api.listOrgPortabilityJobs.mockResolvedValue(jobList());
    await user.click(screen.getByRole("button", { name: "Start over" }));
    expect(await screen.findByLabelText("Archive file")).toBeInTheDocument();
  });

  it("handles a failed validation without any report yet", async () => {
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "validated" }, report: null }),
    );
    renderWizard();
    expect(
      await screen.findByRole("button", { name: "Validate archive" }),
    ).toBeInTheDocument();
  });

  it.each([
    ["queued", "tables", {}, "Validating the archive"],
    [
      "running",
      "applying",
      { apply: { send_set_password_emails: false } },
      "Importing into a new organization.",
    ],
  ])(
    "polls while %s (%s) and can cancel",
    async (status, stage, parameters, text) => {
      const user = userEvent.setup();
      api.listOrgPortabilityJobs.mockResolvedValue(
        jobList(importJob({ status, stage, parameters })),
      );
      api.getImportJob.mockResolvedValue(
        view({ job: { status, stage, parameters } as never }),
      );
      renderWizard();
      expect(await screen.findByText(new RegExp(text))).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Cancel" }));
      await waitFor(() =>
        expect(api.cancelPortabilityJob).toHaveBeenCalledWith("imp-1"),
      );
    },
  );

  it("disables cancel once cancellation was requested", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(importJob({ status: "running", stage: "x" })),
    );
    api.getImportJob.mockResolvedValue(
      view({
        job: {
          status: "running",
          stage: null,
          cancel_requested_at: "2026-12-01T00:00:00Z",
        },
      }),
    );
    renderWizard();
    expect(
      await screen.findByRole("button", { name: "Cancelling..." }),
    ).toBeDisabled();
  });

  it("surfaces a cancel failure", async () => {
    const user = userEvent.setup();
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(importJob({ status: "running", stage: "x" })),
    );
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "running", stage: "x" } }),
    );
    api.cancelPortabilityJob.mockRejectedValue(
      apiError(409, "job_not_cancellable"),
    );
    renderWizard();
    await user.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(
      await screen.findByText(/can no longer be cancelled/),
    ).toBeInTheDocument();
  });

  it("shows the result and the post-import checklist", async () => {
    const user = userEvent.setup();
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(importJob({ status: "completed" })),
    );
    api.getImportJob.mockResolvedValue(
      view({
        job: {
          status: "completed",
          stage: "completed",
          target_organization_id: "org-new",
        },
        report,
      }),
    );
    renderWizard();
    expect(
      await screen.findByText("The import is complete."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("New organization ID: org-new"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Create new API keys. Imported keys are revoked."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Set up single sign-on again and enable it."),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("API keys were imported as revoked. (2)"),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText("Share links get new tokens. (1)"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("New members have no password."),
    ).toBeInTheDocument();
    api.listOrgPortabilityJobs.mockResolvedValue(jobList());
    await user.click(
      screen.getByRole("button", { name: "Import another archive" }),
    );
    expect(await screen.findByLabelText("Archive file")).toBeInTheDocument();
  });

  it("shows a result without a target or report", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(importJob({ status: "completed" })),
    );
    api.getImportJob.mockResolvedValue(
      view({
        job: { status: "completed", target_organization_id: null },
        report: null,
      }),
    );
    renderWizard();
    expect(
      await screen.findByText("The import is complete."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/New organization ID/)).not.toBeInTheDocument();
  });

  it("shows a failed import", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(importJob({ status: "running" })),
    );
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "failed", error_message: "Rolled back." } }),
    );
    const first = renderWizard();
    expect(
      await screen.findByText("The job did not complete. Nothing was kept."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Rolled back.")).not.toBeInTheDocument();
    first.unmount();
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "failed", error_message: "archive_expired" } }),
    );
    const second = renderWizard();
    expect(await screen.findByText(/archive has expired/)).toBeInTheDocument();
    second.unmount();
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "failed", error_message: null } }),
    );
    renderWizard();
    expect(
      await screen.findByText("The import did not complete. Nothing was kept."),
    ).toBeInTheDocument();
  });

  it("shows loading and error states", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(jobList(importJob()));
    api.getImportJob.mockRejectedValue(apiError(500, "boom"));
    renderWizard();
    expect(
      await screen.findByText("Unable to load the import"),
    ).toBeInTheDocument();
  });

  it("shows a loading state while the job list loads", async () => {
    api.listOrgPortabilityJobs.mockReturnValue(new Promise(() => undefined));
    renderWizard();
    expect(await screen.findByText("Loading import")).toBeInTheDocument();
  });

  it("shows loading while the import view loads", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(jobList(importJob()));
    api.getImportJob.mockReturnValue(new Promise(() => undefined));
    renderWizard();
    expect(await screen.findByText("Loading import")).toBeInTheDocument();
  });

  it("ignores failed and expired jobs and export jobs", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(
        importJob({ status: "failed" }),
        importJob({ job_id: "x", status: "expired" }),
        makeJob(),
      ),
    );
    renderWizard();
    expect(await screen.findByLabelText("Archive file")).toBeInTheDocument();
    expect(api.getImportJob).not.toHaveBeenCalled();
  });

  it("maps stages to labels and never prints an unknown stage", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(importJob({ status: "running", stage: "<script>x</script>" })),
    );
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "running", stage: "<script>x</script>" } }),
    );
    const first = renderWizard();
    expect(await screen.findByText(/\(In progress\)/)).toBeInTheDocument();
    first.unmount();
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "running", stage: "creating_organization" } }),
    );
    renderWizard();
    expect(
      await screen.findByText(/Creating the organization/),
    ).toBeInTheDocument();
  });
});
