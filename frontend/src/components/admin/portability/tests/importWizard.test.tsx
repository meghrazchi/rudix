import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { OrgImportWizard } from "@/components/admin/portability/OrgImportWizard";
import {
  apiError,
  jobList,
  makeJob,
} from "@/components/admin/portability/tests/helpers";
import type { ImportJobView } from "@/lib/schemas/org-portability";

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

const upload = (received: number, complete = false) => ({
  job_id: "imp-1",
  received,
  total: 10,
  complete,
  sha256: null,
  max_chunk_bytes: 4,
  min_part_bytes: 2,
});

const report = {
  ok: true,
  archive: {
    format_version: "2.0",
    exported_at: "2026-11-01T00:00:00Z",
    total_rows: 42,
    partial: true,
  },
  errors: [
    {
      code: "e1",
      severity: "error" as const,
      message: "Bad thing",
      table: "t",
      column: null,
      count: 2,
    },
  ],
  warnings: [
    {
      code: "w1",
      severity: "warning" as const,
      message: "Careful",
      table: null,
      column: null,
      count: null,
    },
  ],
  infos: [
    {
      code: "i1",
      severity: "info" as const,
      message: "FYI",
      table: null,
      column: null,
      count: null,
    },
  ],
  plan: {
    id_mode: "remap" as const,
    organization: {
      name: "Acme",
      slug: "acme",
      slug_conflict: true,
      suggested_slug: "acme-2",
      domains: [],
      domain_conflict_count: 0,
    },
    tables: [{ table: "documents", rows_in_archive: 5, to_create: 5 }],
    embedding: {
      decision: "re_embed" as const,
      reason: "model differs",
      vector_points: 1,
      chunks_to_embed: 2,
    },
    identity: { users_in_archive: 3, matched: 1, to_create: 2 },
    follow_ups: [
      {
        code: "rotate_api_keys",
        message: "API keys were imported as revoked.",
        count: 2,
      },
      {
        code: "reshare_links",
        message: "Share links get new tokens.",
        count: 1,
      },
      {
        code: "set_passwords",
        message: "New members have no password.",
        count: null,
      },
    ],
  },
};

function view(
  overrides: Omit<Partial<ImportJobView>, "job"> & {
    job?: Partial<ReturnType<typeof makeJob>>;
  } = {},
): ImportJobView {
  const { job, ...rest } = overrides;
  return {
    job: makeJob({ job_id: "imp-1", job_type: "import", kind: "full", ...job }),
    upload: upload(10, true),
    report: null,
    ...rest,
  } as ImportJobView;
}

function renderWizard() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <OrgImportWizard />
    </QueryClientProvider>,
  );
}

const importJob = (overrides = {}) =>
  makeJob({
    job_id: "imp-1",
    job_type: "import",
    status: "queued",
    stage: "upload",
    ...overrides,
  });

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

describe("visibility", () => {
  it("renders nothing when the import API is disabled", async () => {
    api.probeImportApiEnabled.mockResolvedValue(false);
    const { container } = renderWizard();
    await waitFor(() => expect(api.probeImportApiEnabled).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it("renders nothing without the import permission", () => {
    state.allowed = false;
    const { container } = renderWizard();
    expect(container).toBeEmptyDOMElement();
  });

  it("offers a retry when the probe fails", async () => {
    api.probeImportApiEnabled.mockRejectedValueOnce(
      apiError(429, "rate_limited", null, "req-9"),
    );
    renderWizard();
    expect(await screen.findByText(/Too many requests/i)).toBeInTheDocument();
    api.probeImportApiEnabled.mockResolvedValue(true);
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(
      await screen.findByText("Import an organization archive"),
    ).toBeInTheDocument();
  });
});

describe("upload step", () => {
  it("uploads a file with progress, then asks for the passphrase and validates", async () => {
    const user = userEvent.setup();
    api.uploadImportArchive.mockImplementation(async (_file, options) => {
      options.onProgress({ phase: "uploading", done: 5, total: 10 });
      options.onProgress({ phase: "hashing", done: 10, total: 10 });
      return upload(10, true);
    });
    renderWizard();
    const input = await screen.findByLabelText("Archive file");
    await user.upload(input, new File(["0123456789"], "org.rudix"));
    await user.click(screen.getByRole("button", { name: "Upload archive" }));
    await waitFor(() => expect(api.uploadImportArchive).toHaveBeenCalled());
    expect(api.uploadImportArchive.mock.calls[0]?.[1].resume).toBeUndefined();
    api.listOrgPortabilityJobs.mockResolvedValue(jobList(importJob()));
    api.getImportJob.mockResolvedValue(
      view({ job: { status: "queued", stage: "upload" } }),
    );
    await user.type(
      await screen.findByLabelText("Archive passphrase"),
      "pw-secret",
    );
    await user.click(screen.getByRole("button", { name: "Validate archive" }));
    await waitFor(() =>
      expect(api.validateImport).toHaveBeenCalledWith("imp-1", "pw-secret"),
    );
    await waitFor(() =>
      expect(screen.getByLabelText("Archive passphrase")).toHaveValue(""),
    );
    expect(document.body.textContent).not.toContain("pw-secret");
  });

  it("rejects an empty file and shows upload failures with the request id", async () => {
    const user = userEvent.setup();
    renderWizard();
    const input = await screen.findByLabelText("Archive file");
    await user.upload(input, new File([], "empty.rudix"));
    await user.click(screen.getByRole("button", { name: "Upload archive" }));
    expect(
      await screen.findByText("The selected file is empty."),
    ).toBeInTheDocument();
    api.uploadImportArchive.mockRejectedValue(
      apiError(413, "upload_too_large", null, "req-5"),
    );
    await user.upload(input, new File(["abc"], "big.rudix"));
    await user.click(screen.getByRole("button", { name: "Upload archive" }));
    expect(
      await screen.findByText(/larger than the allowed size/),
    ).toBeInTheDocument();
    expect(screen.getByText("Request ID: req-5")).toBeInTheDocument();
  });

  it("does nothing without a file and can cancel an upload quietly", async () => {
    const user = userEvent.setup();
    let release: () => void = () => undefined;
    api.uploadImportArchive.mockImplementation(
      (
        _file,
        options: { signal: AbortSignal; onProgress: (p: unknown) => void },
      ) =>
        new Promise((_resolve, reject) => {
          options.onProgress({ phase: "finalizing", done: 1, total: 1 });
          release = () => reject(new DOMException("Aborted", "AbortError"));
          options.signal.addEventListener("abort", release);
        }),
    );
    renderWizard();
    const input = await screen.findByLabelText("Archive file");
    expect(
      screen.getByRole("button", { name: "Upload archive" }),
    ).toBeDisabled();
    fireEvent.change(input, { target: { files: [] } });
    await user.upload(input, new File(["abc"], "a.rudix"));
    await user.click(screen.getByRole("button", { name: "Upload archive" }));
    await user.click(
      await screen.findByRole("button", { name: "Cancel upload" }),
    );
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Upload archive" }),
      ).toBeEnabled(),
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("resumes an interrupted upload found on the server", async () => {
    const user = userEvent.setup();
    api.listOrgPortabilityJobs.mockResolvedValue(jobList(importJob()));
    api.getImportJob.mockResolvedValue(
      view({ upload: upload(4), job: { status: "queued", stage: "upload" } }),
    );
    api.uploadImportArchive.mockResolvedValue(upload(10, true));
    renderWizard();
    expect(await screen.findByText(/interrupted at 4 B/)).toBeInTheDocument();
    await user.upload(
      screen.getByLabelText("Archive file"),
      new File(["0123456789"], "o.rudix"),
    );
    await user.click(screen.getByRole("button", { name: "Resume upload" }));
    await waitFor(() =>
      expect(api.uploadImportArchive.mock.calls[0]?.[1].resume).toMatchObject({
        received: 4,
      }),
    );
  });

  it("starts fresh when nothing was received yet", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(jobList(importJob()));
    api.getImportJob.mockResolvedValue(
      view({ upload: null, job: { status: "queued", stage: "upload" } }),
    );
    renderWizard();
    expect(
      await screen.findByRole("button", { name: "Upload archive" }),
    ).toBeInTheDocument();
  });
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
    expect(await screen.findByText("Rolled back.")).toBeInTheDocument();
    first.unmount();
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
});
