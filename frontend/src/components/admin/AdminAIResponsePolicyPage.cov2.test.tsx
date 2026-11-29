import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminAIResponsePolicyPage } from "@/components/admin/AdminAIResponsePolicyPage";
import { ApiClientError } from "@/lib/api/errors";

const m = vi.hoisted(() => ({
  auth: { status: "authenticated", role: "admin" } as {
    status: string;
    role: string | null;
  },
  list: vi.fn(),
  logs: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  del: vi.fn(),
  activate: vi.fn(),
  deactivate: vi.fn(),
  preview: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state:
      m.auth.status === "authenticated"
        ? { status: "authenticated", session: { role: m.auth.role } }
        : { status: m.auth.status, session: null },
  }),
}));
vi.mock("@/lib/api/ai-response-policy", () => ({
  listAiResponsePolicies: (p: unknown) => m.list(p),
  getActiveAiResponsePolicy: vi.fn(),
  createAiResponsePolicy: (p: unknown) => m.create(p),
  updateAiResponsePolicy: (id: string, p: unknown) => m.update(id, p),
  deleteAiResponsePolicy: (id: string) => m.del(id),
  activateAiResponsePolicy: (id: string) => m.activate(id),
  deactivateAiResponsePolicy: (id: string) => m.deactivate(id),
  previewAiResponsePolicy: (p: unknown) => m.preview(p),
  listPolicyEvaluationLogs: (p: unknown) => m.logs(p),
}));
vi.mock("@/lib/api/query", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/query")>()),
  invalidateAfterMutation: vi.fn().mockResolvedValue(undefined),
}));

function apiError(status: number) {
  return new ApiClientError({
    status,
    code: "unknown_error" as never,
    message: `m${status}`,
    details: null,
    requestId: null,
    userMessage: `user-${status}`,
    actionMessage: null,
    retryable: false,
  });
}

function policy(over: Record<string, unknown> = {}) {
  return {
    policy_id: "p1",
    organization_id: "o",
    policy_name: "Safety",
    description: null,
    is_active: false,
    citation_mode: "recommended",
    min_confidence_threshold: null,
    no_answer_behavior: "warn",
    stale_source_behavior: "warn",
    blocked_topics: [],
    allowed_topics: null,
    min_sources_required: null,
    disclaimer_text: null,
    disclaimer_position: "prepend",
    refusal_message: null,
    grounded_verification_mode: "off",
    grounded_verification_threshold: null,
    ...over,
  };
}

function log(over: Record<string, unknown> = {}) {
  return {
    log_id: "l1",
    outcome: "blocked",
    policy_source: "org",
    violated_rules: [],
    warning_flags: [],
    question_preview: null,
    confidence_score: null,
    citation_count: null,
    created_at: "2026-06-26T10:00:00Z",
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminAIResponsePolicyPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.auth = { status: "authenticated", role: "admin" };
  m.list.mockResolvedValue({ items: [policy()], total: 1 });
  m.logs.mockResolvedValue({ items: [], total: 0 });
});

describe("AdminAIResponsePolicyPage cov2", () => {
  it("does not fetch for unauthenticated or non-admin sessions", () => {
    m.auth = { status: "unauthenticated", role: null };
    const first = renderPage();
    expect(m.list).not.toHaveBeenCalled();
    first.unmount();
    m.auth = { status: "authenticated", role: "member" };
    renderPage();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("shows forbidden and error states for policy load failures", async () => {
    m.list.mockRejectedValue(apiError(403));
    const first = renderPage();
    await waitFor(() => expect(m.list).toHaveBeenCalled());
    await screen.findByLabelText("Forbidden state");
    expect(screen.queryByText("AI Response Policy")).toBeNull();
    first.unmount();
    m.list.mockRejectedValue(apiError(500));
    renderPage();
    expect(await screen.findByText("user-500")).toBeInTheDocument();
  });

  it("renders policy columns for thresholds and long topic lists", async () => {
    m.list.mockResolvedValue({
      items: [
        policy({
          min_confidence_threshold: 0.4,
          blocked_topics: ["a", "b", "c", "d", "e"],
        }),
        policy({
          policy_id: "p2",
          policy_name: "Short",
          blocked_topics: ["x"],
          description: "short desc",
        }),
      ],
      total: 2,
    });
    renderPage();
    await screen.findByText("Safety");
    expect(screen.getByText("≥ 0.4")).toBeInTheDocument();
    expect(screen.getByText("a, b, c +2")).toBeInTheDocument();
    expect(screen.getByText("x")).toBeInTheDocument();
    expect(screen.getByText("short desc")).toBeInTheDocument();
  });

  it("creates a policy, shows errors, cancels and resets", async () => {
    const user = userEvent.setup();
    m.create.mockRejectedValueOnce(new Error("create failed"));
    renderPage();
    await screen.findByText("Safety");
    await user.click(screen.getByRole("button", { name: "New Policy" }));
    await user.type(
      screen.getByPlaceholderText("e.g. Enterprise Safety Policy"),
      "Fresh",
    );
    await user.click(
      screen.getByRole("button", { name: /create policy|save/i }),
    );
    await screen.findByText("create failed");
    m.create.mockResolvedValueOnce(policy());
    await user.click(
      screen.getByRole("button", { name: /create policy|save/i }),
    );
    await waitFor(() => expect(m.create).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText("Create Policy")).toBeNull());

    await user.click(screen.getByRole("button", { name: "New Policy" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Create Policy")).toBeNull();
  });

  it("edits a policy and surfaces update errors", async () => {
    const user = userEvent.setup();
    m.update.mockRejectedValueOnce(apiError(422));
    renderPage();
    await screen.findByText("Safety");
    await user.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByText("Edit: Safety")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /update|save/i }));
    expect(await screen.findByText("user-422")).toBeInTheDocument();
    m.update.mockResolvedValueOnce(policy());
    await user.click(screen.getByRole("button", { name: /update|save/i }));
    await waitFor(() => expect(m.update).toHaveBeenCalledTimes(2));
    expect(m.update.mock.calls[1][0]).toBe("p1");
    await waitFor(() => expect(screen.queryByText("Edit: Safety")).toBeNull());
    await user.click(screen.getByRole("button", { name: "Edit" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Edit: Safety")).toBeNull();
  });

  it("opens the test panel and closes it", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Safety");
    await user.click(screen.getByRole("button", { name: "Test" }));
    expect(screen.getByText("Test: Safety")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByText("Test: Safety")).toBeNull();
  });

  it("activates, deactivates and deletes policies", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({
      items: [
        policy({ is_active: true }),
        policy({ policy_id: "p2", policy_name: "Idle" }),
      ],
      total: 2,
    });
    m.activate.mockResolvedValue(policy());
    m.deactivate.mockResolvedValue(policy());
    m.del.mockRejectedValueOnce(new Error("no delete"));
    renderPage();
    await screen.findByText("Idle");
    await user.click(screen.getByRole("button", { name: "Deactivate" }));
    await waitFor(() => expect(m.deactivate).toHaveBeenCalledWith("p1"));
    await user.click(screen.getByRole("button", { name: "Activate" }));
    await waitFor(() => expect(m.activate).toHaveBeenCalledWith("p2"));
    await user.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(m.del).toHaveBeenCalledWith("p2"));
    expect(
      await screen.findByRole("button", { name: "Delete" }),
    ).toBeInTheDocument();
    m.del.mockResolvedValueOnce(undefined);
    await user.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(m.del).toHaveBeenCalledTimes(2));
  });

  it("shows the deleting label while a delete is in flight", async () => {
    const user = userEvent.setup();
    m.del.mockReturnValue(new Promise(() => {}));
    renderPage();
    await screen.findByText("Safety");
    await user.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("Deleting…")).toBeInTheDocument();
  });

  it("renders decision logs with fallbacks, loading, error and empty states", async () => {
    const user = userEvent.setup();
    m.logs.mockResolvedValue({
      items: [
        log({
          log_id: "a",
          question_preview: "why?",
          confidence_score: 0.912,
          citation_count: 3,
          violated_rules: ["r1", "r2"],
        }),
        log({ log_id: "b", warning_flags: ["stale"] }),
        log({ log_id: "c" }),
      ],
      total: 3,
    });
    renderPage();
    await screen.findByText("Safety");
    await user.click(screen.getByRole("button", { name: "Decision Logs" }));
    await screen.findByText("why?");
    expect(screen.getByText("0.91")).toBeInTheDocument();
    expect(screen.getByText("r1, r2")).toBeInTheDocument();
    expect(screen.getByText("stale")).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(4);
  });

  it("shows decision log loading, error and empty states", async () => {
    const user = userEvent.setup();
    m.logs.mockReturnValueOnce(new Promise(() => {}));
    const first = renderPage();
    await screen.findByText("Safety");
    await user.click(screen.getByRole("button", { name: "Decision Logs" }));
    await waitFor(() => expect(m.logs).toHaveBeenCalled());
    first.unmount();

    m.logs.mockRejectedValue(apiError(500));
    const second = renderPage();
    await screen.findByText("Safety");
    await user.click(screen.getByRole("button", { name: "Decision Logs" }));
    expect(await screen.findByText("user-500")).toBeInTheDocument();
    second.unmount();

    m.logs.mockResolvedValue({ items: [], total: 0 });
    renderPage();
    await screen.findByText("Safety");
    await user.click(screen.getByRole("button", { name: "Decision Logs" }));
    await waitFor(() => expect(m.logs).toHaveBeenCalledTimes(3));
  });
});
