import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { FullExportSection } from "@/components/admin/portability/FullExportSection";
import {
  apiError,
  jobList,
  makeJob,
} from "@/components/admin/portability/tests/helpers";

const api = vi.hoisted(() => ({
  listOrgPortabilityJobs: vi.fn(),
  createFullExport: vi.fn(),
  downloadFullExport: vi.fn(),
  downloadFullExportToSink: vi.fn(),
  reauthenticate: vi.fn(),
}));

vi.mock("@/lib/use-feature-flags", () => ({
  useFeatureFlags: () => ({ flags: { organization_full_export: true } }),
}));
vi.mock("@/lib/use-permissions", () => ({
  useEffectivePermissions: () => ({
    hasAllPermissions: () => true,
    isLoading: false,
  }),
}));
vi.mock("@/lib/api/org-portability", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/org-portability")>()),
  listOrgPortabilityJobs: api.listOrgPortabilityJobs,
  createFullExport: api.createFullExport,
  downloadFullExport: api.downloadFullExport,
  downloadFullExportToSink: api.downloadFullExportToSink,
}));
vi.mock("@/lib/api/model-credentials", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/model-credentials")>()),
  reauthenticate: api.reauthenticate,
}));

const PASS = "correct horse battery";
const w = window as unknown as { showSaveFilePicker?: unknown };

function renderSection() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return {
    client,
    ...render(
      <QueryClientProvider client={client}>
        <FullExportSection />
      </QueryClientProvider>,
    ),
  };
}

const completed = () =>
  jobList(makeJob({ status: "completed", download_available: true }));

beforeEach(() => {
  vi.clearAllMocks();
  api.listOrgPortabilityJobs.mockResolvedValue(jobList());
  api.createFullExport.mockResolvedValue(makeJob());
  api.reauthenticate.mockResolvedValue({
    reauth_token: "tok",
    expires_in: 300,
  });
});
afterEach(() => {
  delete w.showSaveFilePicker;
});

describe("streaming download", () => {
  it("opens the picker first, streams with progress and can cancel", async () => {
    const user = userEvent.setup();
    const handle = { createWritable: vi.fn() };
    w.showSaveFilePicker = vi.fn().mockResolvedValue(handle);
    api.listOrgPortabilityJobs.mockResolvedValue(completed());
    let abort: AbortSignal | undefined;
    api.downloadFullExportToSink.mockImplementation(
      (_id: string, _sink: unknown, options: Record<string, never>) => {
        const opts = options as unknown as {
          signal: AbortSignal;
          onProgress: (p: { received: number; total: number | null }) => void;
        };
        abort = opts.signal;
        opts.onProgress({ received: 1024, total: 2048 });
        return new Promise((_resolve, reject) =>
          opts.signal.addEventListener("abort", () =>
            reject(new Error("aborted")),
          ),
        );
      },
    );
    renderSection();
    expect(await screen.findByText(/Available until/)).toBeInTheDocument();
    expect(screen.queryByText(/command line tool/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Download archive" }));
    expect(w.showSaveFilePicker).toHaveBeenCalledWith({
      suggestedName: "rudix-organization-job-1.rudix",
    });
    expect(
      await screen.findByText(/Downloaded 1.0 KB of 2.0 KB/),
    ).toBeVisible();
    expect(
      screen.getByRole("progressbar", { name: "Download progress" }),
    ).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Cancel download" }));
    await waitFor(() => expect(abort?.aborted).toBe(true));
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Download archive" }),
      ).toBeEnabled(),
    );
    expect(screen.queryByRole("alert")).toBeNull();
    expect(api.downloadFullExport).not.toHaveBeenCalled();
  });

  it("shows received bytes when the size is unknown and completes", async () => {
    const user = userEvent.setup();
    w.showSaveFilePicker = vi.fn().mockResolvedValue({});
    api.listOrgPortabilityJobs.mockResolvedValue(completed());
    let finish: () => void = () => undefined;
    api.downloadFullExportToSink.mockImplementation(
      (_id: string, _sink: unknown, options: Record<string, never>) => {
        const opts = options as unknown as {
          onProgress: (p: { received: number; total: number | null }) => void;
        };
        opts.onProgress({ received: 512, total: null });
        return new Promise<number>((resolve) => {
          finish = () => resolve(512);
        });
      },
    );
    renderSection();
    await user.click(
      await screen.findByRole("button", { name: "Download archive" }),
    );
    expect(await screen.findByText("Downloaded 512 B")).toBeVisible();
    expect(
      screen.queryByRole("progressbar", { name: "Download progress" }),
    ).toBeNull();
    finish();
    await waitFor(() =>
      expect(screen.queryByText("Downloaded 512 B")).toBeNull(),
    );
  });

  it("maps a streaming failure to a safe message", async () => {
    const user = userEvent.setup();
    w.showSaveFilePicker = vi.fn().mockResolvedValue({});
    api.listOrgPortabilityJobs.mockResolvedValue(completed());
    api.downloadFullExportToSink.mockRejectedValue(
      apiError(416, "range", null, "req-5"),
    );
    renderSection();
    await user.click(
      await screen.findByRole("button", { name: "Download archive" }),
    );
    expect(await screen.findByText(/could not be continued/)).toBeVisible();
    expect(screen.getByText("Request ID: req-5")).toBeVisible();
  });

  it("falls back to a buffered download and recommends the CLI", async () => {
    const user = userEvent.setup();
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    api.downloadFullExport.mockResolvedValue(new Blob(["x"]));
    api.listOrgPortabilityJobs.mockResolvedValue(completed());
    renderSection();
    expect(await screen.findByText(/command line tool/)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Download archive" }));
    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalled());
    expect(api.downloadFullExportToSink).not.toHaveBeenCalled();
  });

  it("stays quiet when the picker is dismissed and surfaces other picker errors", async () => {
    const user = userEvent.setup();
    api.listOrgPortabilityJobs.mockResolvedValue(completed());
    w.showSaveFilePicker = vi
      .fn()
      .mockRejectedValueOnce(new DOMException("closed", "AbortError"))
      .mockRejectedValueOnce(apiError(403, "forbidden"));
    renderSection();
    const button = await screen.findByRole("button", {
      name: "Download archive",
    });
    await user.click(button);
    await waitFor(() => expect(w.showSaveFilePicker).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("alert")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Download archive" }));
    expect(await screen.findByText(/do not have permission/)).toBeVisible();
    expect(api.downloadFullExportToSink).not.toHaveBeenCalled();
  });
});

describe("passphrase hygiene", () => {
  async function fill(user: ReturnType<typeof userEvent.setup>) {
    await user.type(screen.getByLabelText("Passphrase"), PASS);
    await user.type(screen.getByLabelText("Confirm passphrase"), PASS);
    await user.click(
      screen.getByLabelText(/I understand that a lost passphrase/),
    );
  }

  it("keeps the passphrase out of the mutation cache and the form after success", async () => {
    const user = userEvent.setup();
    api.createFullExport
      .mockRejectedValueOnce(apiError(403, "reauth_required"))
      .mockResolvedValueOnce(makeJob());
    const { client } = renderSection();
    await fill(user);
    await user.click(
      screen.getByRole("button", { name: "Confirm password and export" }),
    );
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText("Password"), "pw");
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(api.createFullExport).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(JSON.stringify(client.getMutationCache().getAll())).not.toContain(
        PASS,
      ),
    );
  });

  it("clears both passphrase fields after a failed submit but keeps options", async () => {
    const user = userEvent.setup();
    api.createFullExport
      .mockRejectedValueOnce(apiError(403, "reauth_required"))
      .mockRejectedValueOnce(apiError(422, "passphrase_invalid"));
    const { client } = renderSection();
    await fill(user);
    await user.click(screen.getByRole("checkbox", { name: /^Strict mode/ }));
    await user.click(
      screen.getByRole("button", { name: "Confirm password and export" }),
    );
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText("Password"), "pw");
    await user.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(api.createFullExport).toHaveBeenCalledTimes(2));
    expect(await screen.findByText(/passphrase is too short/)).toBeVisible();
    expect(screen.getByLabelText("Passphrase")).toHaveValue("");
    expect(screen.getByLabelText("Confirm passphrase")).toHaveValue("");
    expect(
      screen.getByRole("checkbox", { name: /^Strict mode/ }),
    ).toBeChecked();
    expect(JSON.stringify(client.getMutationCache().getAll())).not.toContain(
      PASS,
    );
  });
});
