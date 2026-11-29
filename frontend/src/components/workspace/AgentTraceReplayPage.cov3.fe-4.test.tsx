import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AgentTraceReplayPage } from "@/components/workspace/AgentTraceReplayPage";
import type { AgentTraceEvent, AgentTraceResponse } from "@/lib/api/agent";

const mockApi = vi.hoisted(() => ({
  getAgentRunTrace: vi.fn(),
  exportAgentRunTrace: vi.fn(),
  shareAgentRunTrace: vi.fn(),
}));

vi.mock("@/lib/api/agent", () => ({
  getAgentRunTrace: (...args: unknown[]) => mockApi.getAgentRunTrace(...args),
  exportAgentRunTrace: (...args: unknown[]) =>
    mockApi.exportAgentRunTrace(...args),
  shareAgentRunTrace: (...args: unknown[]) =>
    mockApi.shareAgentRunTrace(...args),
}));

const NOW = "2026-06-20T10:00:00.000Z";
const RUN_ID = "run-cov3-abcdef";

function event(overrides: Partial<AgentTraceEvent> = {}): AgentTraceEvent {
  return {
    event_type: "step_completed",
    run_id: RUN_ID,
    timestamp: NOW,
    data: {},
    ...overrides,
  };
}

function makeTrace(
  overrides: Partial<AgentTraceResponse> = {},
): AgentTraceResponse {
  return {
    run_id: RUN_ID,
    organization_id: "org-1",
    status: "completed",
    objective: "Review contracts",
    surface: "api",
    started_at: NOW,
    completed_at: NOW,
    cancelled_at: null,
    created_at: NOW,
    total_cost_usd: null,
    error_message: null,
    trace_request_id: null,
    redacted: false,
    timeline: [],
    total_events: 0,
    step_count: 0,
    tool_call_count: 0,
    approval_count: 0,
    policy_snapshot: null,
    ...overrides,
  };
}

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AgentTraceReplayPage runId={RUN_ID} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.resetAllMocks();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("AgentTraceReplayPage summary and timeline", () => {
  it("shows placeholders for a cancelled run without objective or start", async () => {
    mockApi.getAgentRunTrace.mockResolvedValue(
      makeTrace({
        objective: null,
        status: "cancelled",
        started_at: null,
        completed_at: null,
        cancelled_at: NOW,
      }),
    );
    renderPage();

    expect(await screen.findByText("(no objective)")).toBeInTheDocument();
    expect(screen.getByText("Started: —")).toBeInTheDocument();
    expect(
      screen.getByText(`Cancelled: ${new Date(NOW).toLocaleString()}`),
    ).toBeInTheDocument();
    expect(screen.queryByText(/^Completed:/)).not.toBeInTheDocument();
    expect(screen.queryByText(/^Cost:/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Trace ID:/)).not.toBeInTheDocument();
  });

  it("falls back to the raw timestamp when formatting throws", async () => {
    vi.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new RangeError("bad locale");
    });
    mockApi.getAgentRunTrace.mockResolvedValue(
      makeTrace({ completed_at: null }),
    );
    renderPage();

    expect(await screen.findByText(`Started: ${NOW}`)).toBeInTheDocument();
  });

  it("labels unknown events and formats long durations and errors", async () => {
    mockApi.getAgentRunTrace.mockResolvedValue(
      makeTrace({
        total_events: 2,
        timeline: [
          event({
            event_type: "custom_checkpoint",
            data: { duration_ms: 1500, error_message: "Checkpoint failed" },
          }),
          event({ timestamp: "", data: { latency_ms: 125_000 } }),
        ],
      }),
    );
    renderPage();

    expect(await screen.findByText("1.5s")).toBeInTheDocument();
    expect(screen.getByText("2m 5s")).toBeInTheDocument();
    expect(screen.getByText("Checkpoint failed")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /custom_checkpoint/ }),
    ).toHaveTextContent("info");
    expect(screen.getByRole("button", { name: /2m 5s/ })).toHaveTextContent(
      "—",
    );
  });

  it("only expands events that carry data", async () => {
    const user = userEvent.setup();
    mockApi.getAgentRunTrace.mockResolvedValue(
      makeTrace({
        timeline: [
          event({ event_type: "run_started", data: {} }),
          event({
            event_type: "tool_result",
            data: { output: { hits: 3 }, skipped: null },
          }),
          // not an object: the row expands but has no entries to list
          event({
            event_type: "run_failed",
            data: "opaque" as unknown as Record<string, unknown>,
          }),
        ],
      }),
    );
    renderPage();

    const empty = await screen.findByRole("button", { name: /Run Started/ });
    await user.click(empty);
    expect(empty).toHaveAttribute("aria-expanded", "false");
    expect(empty).not.toHaveTextContent("expand_more");

    const full = screen.getByRole("button", { name: /Tool Result/ });
    await user.click(full);
    expect(screen.getByText('{"hits":3}')).toBeInTheDocument();
    expect(screen.queryByText("skipped:")).not.toBeInTheDocument();

    const opaque = screen.getByRole("button", { name: /Run Failed/ });
    await user.click(opaque);
    expect(opaque).toHaveAttribute("aria-expanded", "true");
    expect(screen.queryByText("0:")).not.toBeInTheDocument();
  });

  it("retries a failed trace request", async () => {
    const user = userEvent.setup();
    mockApi.getAgentRunTrace
      .mockRejectedValueOnce(new Error("boom"))
      .mockResolvedValue(makeTrace());
    renderPage();

    await user.click(await screen.findByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Trace Replay")).toBeInTheDocument();
    expect(mockApi.getAgentRunTrace).toHaveBeenCalledTimes(2);
  });
});

describe("AgentTraceReplayPage export", () => {
  beforeEach(() => {
    mockApi.getAgentRunTrace.mockResolvedValue(makeTrace());
  });

  it("disables the button while exporting", async () => {
    const user = userEvent.setup();
    mockApi.exportAgentRunTrace.mockReturnValue(new Promise(() => {}));
    renderPage();

    await user.click(await screen.findByRole("button", { name: /Export/ }));

    expect(
      await screen.findByRole("button", { name: /Exporting…/ }),
    ).toBeDisabled();
  });

  it("shows the export error", async () => {
    const user = userEvent.setup();
    mockApi.exportAgentRunTrace.mockRejectedValue(new Error("Export denied"));
    renderPage();

    await user.click(await screen.findByRole("button", { name: /Export/ }));

    expect(await screen.findByText("Export denied")).toBeInTheDocument();
  });
});

describe("AgentTraceReplayPage sharing", () => {
  const shareResponse = {
    token_id: "token-1",
    token: "raw",
    expires_at: "2026-06-27T10:00:00.000Z",
    label: "Ticket 9",
    share_url: "http://testserver/agent/traces/shared/raw",
  };

  beforeEach(() => {
    mockApi.getAgentRunTrace.mockResolvedValue(makeTrace());
  });

  async function openShare() {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: /Share/ }));
    const dialog = screen.getByRole("dialog", { name: "Share trace" });
    return { user, dialog: within(dialog) };
  }

  it("closes the share dialog without creating a link", async () => {
    const { user, dialog } = await openShare();

    await user.click(dialog.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(mockApi.shareAgentRunTrace).not.toHaveBeenCalled();
  });

  it("sends the label and expiry, then copies and closes the link", async () => {
    mockApi.shareAgentRunTrace.mockResolvedValue(shareResponse);
    const { user, dialog } = await openShare();
    const writeText = vi
      .spyOn(navigator.clipboard, "writeText")
      .mockResolvedValue(undefined);

    await user.type(dialog.getByLabelText("Label (optional)"), "  Ticket 9 ");
    await user.selectOptions(dialog.getByLabelText("Expires in"), "168");
    await user.click(dialog.getByRole("button", { name: "Create Link" }));

    const result = await screen.findByRole("dialog", {
      name: "Share link created",
    });
    expect(mockApi.shareAgentRunTrace).toHaveBeenCalledWith(RUN_ID, {
      label: "Ticket 9",
      expires_in_hours: 168,
    });

    const copy = within(result).getByRole("button", { name: "Copy link" });
    await user.click(copy);
    expect(writeText).toHaveBeenCalledWith(shareResponse.share_url);
    await waitFor(() => expect(copy.textContent).toBe("check"));
    await waitFor(() => expect(copy.textContent).toBe("content_copy"), {
      timeout: 3_000,
    });

    await user.click(within(result).getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows pending then error states with a null label", async () => {
    let rejectShare: (error: Error) => void = () => {};
    mockApi.shareAgentRunTrace.mockReturnValue(
      new Promise((_resolve, reject) => {
        rejectShare = reject;
      }),
    );
    const { user, dialog } = await openShare();

    await user.click(dialog.getByRole("button", { name: "Create Link" }));
    expect(
      await screen.findByRole("button", { name: "Creating…" }),
    ).toBeDisabled();
    expect(mockApi.shareAgentRunTrace).toHaveBeenCalledWith(RUN_ID, {
      label: null,
      expires_in_hours: 48,
    });

    rejectShare(new Error("Sharing disabled"));

    expect(await screen.findByText("Sharing disabled")).toBeInTheDocument();
    expect(
      screen.getByRole("dialog", { name: "Share trace" }),
    ).toBeInTheDocument();
  });
});
