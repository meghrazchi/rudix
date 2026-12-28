import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { FullExportSection } from "@/components/admin/portability/FullExportSection";
import {
  apiError,
  jobList,
  makeJob,
} from "@/components/admin/portability/tests/helpers";

const state = vi.hoisted(() => ({
  flag: true,
  allowed: true,
  permissionLoading: false,
}));
const api = vi.hoisted(() => ({
  listOrgPortabilityJobs: vi.fn(),
  createFullExport: vi.fn(),
  downloadFullExport: vi.fn(),
  cancelPortabilityJob: vi.fn(),
  reauthenticate: vi.fn(),
}));

vi.mock("@/lib/use-feature-flags", () => ({
  useFeatureFlags: () => ({
    flags: { organization_full_export: state.flag },
  }),
}));
vi.mock("@/lib/use-permissions", () => ({
  useEffectivePermissions: () => ({
    hasAllPermissions: () => state.allowed,
    isLoading: state.permissionLoading,
  }),
}));
vi.mock("@/lib/api/org-portability", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/org-portability")>()),
  listOrgPortabilityJobs: api.listOrgPortabilityJobs,
  createFullExport: api.createFullExport,
  downloadFullExport: api.downloadFullExport,
  cancelPortabilityJob: api.cancelPortabilityJob,
}));
vi.mock("@/lib/api/model-credentials", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/model-credentials")>()),
  reauthenticate: api.reauthenticate,
}));

const PASS = "correct horse battery";

function renderSection() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <FullExportSection />
    </QueryClientProvider>,
  );
}

async function fillValid(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText("Passphrase"), PASS);
  await user.type(screen.getByLabelText("Confirm passphrase"), PASS);
  await user.click(
    screen.getByLabelText(/I understand that a lost passphrase/),
  );
}

const submit = () =>
  screen.getByRole("button", { name: "Confirm password and export" });

beforeEach(() => {
  vi.clearAllMocks();
  state.flag = true;
  state.allowed = true;
  state.permissionLoading = false;
  api.listOrgPortabilityJobs.mockResolvedValue(jobList());
  api.createFullExport.mockResolvedValue(makeJob());
  api.cancelPortabilityJob.mockResolvedValue(makeJob());
  api.downloadFullExport.mockResolvedValue(new Blob(["x"]));
  api.reauthenticate.mockResolvedValue({
    reauth_token: "tok",
    expires_in: 300,
  });
});

describe("gating", () => {
  it("renders nothing while the flag is off", () => {
    state.flag = false;
    const { container } = renderSection();
    expect(container).toBeEmptyDOMElement();
    expect(api.listOrgPortabilityJobs).not.toHaveBeenCalled();
  });

  it("renders nothing for a user without the export permission", () => {
    state.allowed = false;
    const { container } = renderSection();
    expect(container).toBeEmptyDOMElement();
    expect(api.listOrgPortabilityJobs).not.toHaveBeenCalled();
  });

  it("renders nothing while permissions load", () => {
    state.permissionLoading = true;
    const { container } = renderSection();
    expect(container).toBeEmptyDOMElement();
  });
});

describe("form", () => {
  it("shows what is not transferred and the empty state", async () => {
    renderSection();
    expect(
      screen.getByText("What is not included in the archive"),
    ).toBeInTheDocument();
    expect(
      await screen.findByText(/No full organization export/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/The passphrase cannot be recovered/),
    ).toBeInTheDocument();
  });

  it("validates passphrase length, match, acknowledgement, dates and scopes", async () => {
    const user = userEvent.setup();
    renderSection();
    await user.type(screen.getByLabelText("Passphrase"), "short");
    await user.type(screen.getByLabelText("Confirm passphrase"), "other");
    await user.type(screen.getByLabelText("From"), "2026-05-01");
    await user.type(screen.getByLabelText("To"), "2026-04-01");
    await user.click(screen.getByLabelText("Chat history"));
    await user.click(screen.getByLabelText("Usage records"));
    await user.click(screen.getByLabelText("Audit logs"));
    await user.click(submit());
    expect(
      await screen.findByText("Use at least 12 characters."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("The passphrases do not match."),
    ).toBeInTheDocument();
    expect(screen.getByText(/Confirm that you understand/)).toBeInTheDocument();
    expect(screen.getByText(/must not be before/)).toBeInTheDocument();
    expect(
      screen.getByText(/Choose at least one history type/),
    ).toBeInTheDocument();
    expect(api.createFullExport).not.toHaveBeenCalled();
  });

  it("rejects a passphrase that is too long", async () => {
    const user = userEvent.setup();
    renderSection();
    await user.click(
      screen.getByLabelText(/I understand that a lost passphrase/),
    );
    await user.click(screen.getByLabelText("Passphrase"));
    await user.paste("a".repeat(1025));
    await user.click(submit());
    expect(
      await screen.findByText("The passphrase is too long."),
    ).toBeInTheDocument();
  });

  it("re-authenticates when asked and retries with the single-use token", async () => {
    const user = userEvent.setup();
    api.createFullExport
      .mockRejectedValueOnce(apiError(403, "reauth_required"))
      .mockResolvedValueOnce(makeJob());
    renderSection();
    await fillValid(user);
    await user.click(screen.getByRole("checkbox", { name: /^Strict mode/ }));
    await user.click(submit());
    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).getByText(/fresh confirmation of your password/),
    ).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Password"), "pw");
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(api.createFullExport).toHaveBeenCalledTimes(2));
    const [body, token] = api.createFullExport.mock.calls[1] as [
      { passphrase: string; options: { strict: boolean } },
      string,
    ];
    expect(token).toBe("tok");
    expect(body.options.strict).toBe(true);
    expect(body.passphrase).toBe(PASS);
    await waitFor(() =>
      expect(screen.getByLabelText("Passphrase")).toHaveValue(""),
    );
    expect(document.body.textContent).not.toContain(PASS);
  });

  it("stays quiet when the re-authentication is cancelled", async () => {
    const user = userEvent.setup();
    api.createFullExport.mockRejectedValue(apiError(403, "reauth_required"));
    renderSection();
    await fillValid(user);
    await user.click(submit());
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Passphrase")).toHaveValue("");
  });

  it.each([
    [429, "rate_limited", "Too many requests"],
    [409, "job_already_running", "Another export or import is already running"],
    [422, "passphrase_invalid", "too short or not accepted"],
    [403, "feature_disabled", "not enabled for this organization"],
    [500, "weird", "Something went wrong"],
  ])(
    "shows a safe message and request id for %s %s",
    async (status, code, text) => {
      const user = userEvent.setup();
      api.createFullExport.mockRejectedValue(
        apiError(status, code, null, "req-77"),
      );
      renderSection();
      await fillValid(user);
      await user.click(submit());
      expect(await screen.findByText(new RegExp(text))).toBeInTheDocument();
      expect(screen.getByText("Request ID: req-77")).toBeInTheDocument();
      expect(document.body.textContent).not.toContain(PASS);
    },
  );
});

describe("job panel", () => {
  it("shows progress and cancels a running export", async () => {
    const user = userEvent.setup();
    api.listOrgPortabilityJobs.mockResolvedValue(jobList(makeJob()));
    renderSection();
    expect(
      await screen.findByText("Stage: Exporting data"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("progressbar", { name: "Export progress" }),
    ).toHaveAttribute("aria-valuenow", "40");
    expect(
      screen.getByText(/Tables 4\/10, rows 120, files 3, 2.0 KB/),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel export" }));
    await waitFor(() =>
      expect(api.cancelPortabilityJob).toHaveBeenCalledWith("job-1"),
    );
  });

  it("falls back to a generic stage label and disables cancel once requested", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(
        makeJob({
          stage: "mystery",
          progress: null,
          cancel_requested_at: "2026-12-01T10:05:00Z",
        }),
      ),
    );
    renderSection();
    expect(await screen.findByText("Stage: In progress")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Cancelling..." }),
    ).toBeDisabled();
  });

  it("uses the status when there is no stage", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(
        makeJob({
          stage: null,
          status: "queued",
          progress: { tables_total: "x" },
        }),
      ),
    );
    renderSection();
    expect(await screen.findByText("Stage: Queued")).toBeInTheDocument();
  });

  it("downloads a completed export and shows its expiry", async () => {
    const user = userEvent.setup();
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(
        makeJob({
          status: "completed",
          download_available: true,
          expires_at: "2026-12-08T10:00:00Z",
        }),
      ),
    );
    renderSection();
    expect(await screen.findByText(/Available until/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Download archive" }));
    await waitFor(() =>
      expect(api.downloadFullExport).toHaveBeenCalledWith("job-1"),
    );
    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalled());
  });

  it("shows an unknown expiry and a download error", async () => {
    const user = userEvent.setup();
    api.downloadFullExport.mockRejectedValue(apiError(410, "archive_expired"));
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(makeJob({ status: "completed", download_available: true })),
    );
    renderSection();
    expect(
      await screen.findByText(/Available until unknown/),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Download archive" }));
    expect(await screen.findByText(/archive has expired/)).toBeInTheDocument();
  });

  it("explains an expired archive and a failed export", async () => {
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(makeJob({ status: "completed", download_available: false })),
    );
    const first = renderSection();
    expect(
      await screen.findByText(/The archive has expired/),
    ).toBeInTheDocument();
    first.unmount();
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(
        makeJob({ status: "failed", error_message: "Export failed safely." }),
      ),
    );
    renderSection();
    expect(
      await screen.findByText("The job did not complete. Nothing was kept."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Export failed safely.")).toBeNull();
  });

  it("shows loading and error states for the job list", async () => {
    api.listOrgPortabilityJobs.mockRejectedValue(apiError(429, "rate_limited"));
    renderSection();
    expect(screen.getByText("Loading exports")).toBeInTheDocument();
    expect(await screen.findByText(/Too many requests/i)).toBeInTheDocument();
  });

  it("ignores metadata jobs and surfaces a cancel failure", async () => {
    const user = userEvent.setup();
    api.cancelPortabilityJob.mockRejectedValue(
      apiError(409, "job_not_cancellable"),
    );
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(makeJob({ job_id: "old", kind: "metadata_v1" }), makeJob()),
    );
    renderSection();
    await user.click(
      await screen.findByRole("button", { name: "Cancel export" }),
    );
    expect(
      await screen.findByText(/can no longer be cancelled/),
    ).toBeInTheDocument();
  });
});

describe("more states", () => {
  it("shows the downloading label while a download runs", async () => {
    const user = userEvent.setup();
    api.downloadFullExport.mockReturnValue(new Promise(() => undefined));
    api.listOrgPortabilityJobs.mockResolvedValue(
      jobList(makeJob({ status: "completed", download_available: true })),
    );
    renderSection();
    await user.click(
      await screen.findByRole("button", { name: "Download archive" }),
    );
    expect(
      await screen.findByRole("button", { name: "Downloading..." }),
    ).toBeDisabled();
  });

  it("retries a failed job list", async () => {
    const user = userEvent.setup();
    api.listOrgPortabilityJobs.mockRejectedValueOnce(apiError(500, "boom"));
    renderSection();
    await screen.findByText("Unable to load exports");
    await user.click(screen.getByRole("button", { name: /retry/i }));
    expect(
      await screen.findByText(/No full organization export/),
    ).toBeInTheDocument();
  });
});
