import { screen, waitFor, fireEvent } from "@testing-library/react";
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
  upload,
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
