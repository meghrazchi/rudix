import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminModelProfilesPage } from "@/components/admin/AdminModelProfilesPage";
import { ApiClientError } from "@/lib/api/errors";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  list: vi.fn(),
  effective: vi.fn(),
  upsert: vi.fn(),
  del: vi.fn(),
  validate: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: m.role } },
  }),
}));
vi.mock("@/lib/api/model-profiles", () => ({
  listModelProfiles: () => m.list(),
  getEffectiveModelPolicy: () => m.effective(),
  upsertModelProfile: (t: string, p: unknown) => m.upsert(t, p),
  deleteModelProfile: (t: string) => m.del(t),
  validateModelProfile: (p: unknown) => m.validate(p),
}));

function apiError(status: number, requestId: string | null = null) {
  return new ApiClientError({
    status,
    code: "unknown_error" as never,
    message: `m${status}`,
    details: null,
    requestId,
    userMessage: `user-${status}`,
    actionMessage: null,
    retryable: false,
  });
}

const TASKS = [
  "chat",
  "summarization",
  "comparison",
  "embeddings",
  "evaluations",
  "agentic",
];

function effective(over: Record<string, unknown> = {}) {
  return {
    organization_id: "o",
    profiles: TASKS.map((task_type) => ({
      task_type,
      provider_type: "openai",
      base_model: "gpt-4o",
      source: "env_default",
      version: 0,
    })),
    feature_local_llm_enabled: true,
    feature_local_embeddings_enabled: true,
    feature_fallback_enabled: true,
    feature_request_override_enabled: true,
    ...over,
  };
}

function profile(over: Record<string, unknown> = {}) {
  return {
    profile_id: "p1",
    organization_id: "o",
    profile_name: "Custom chat",
    task_type: "chat",
    provider_type: "ollama",
    base_model: "llama3",
    max_tokens: 512,
    temperature: 0.2,
    json_mode: true,
    streaming: false,
    fallback_provider_key: "openai",
    is_active: true,
    is_experimental: false,
    version: 2,
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminModelProfilesPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.role = "admin";
  m.list.mockResolvedValue({ items: [], total: 0 });
  m.effective.mockResolvedValue(effective());
  m.validate.mockResolvedValue({ valid: true, issues: [] });
});

describe("AdminModelProfilesPage cov2", () => {
  it("shows enabled feature flags and handles missing lists", async () => {
    m.list.mockResolvedValue({ items: undefined, total: 0 });
    renderPage();
    await screen.findByText("Feature flags");
    expect(screen.getAllByText("enabled")).toHaveLength(4);
  });

  it("shows disabled feature flags", async () => {
    m.effective.mockResolvedValue(
      effective({
        feature_local_llm_enabled: false,
        feature_local_embeddings_enabled: false,
        feature_fallback_enabled: false,
        feature_request_override_enabled: false,
      }),
    );
    renderPage();
    await screen.findByText("Feature flags");
    expect(screen.getAllByText("disabled")).toHaveLength(4);
  });

  it("renders without resolved profiles when the policy has none", async () => {
    m.effective.mockResolvedValue({ ...effective(), profiles: undefined });
    renderPage();
    await screen.findByText("Feature flags");
    expect(screen.queryByText("env default")).toBeNull();
  });

  it("shows the forbidden state with request id when the policy is denied", async () => {
    m.effective.mockRejectedValue(apiError(403, "req-mp"));
    renderPage();
    await screen.findByText("Model profiles unavailable");
    expect(screen.getByText(/req-mp/)).toBeInTheDocument();
  });

  it("retries a failed policy load", async () => {
    const user = userEvent.setup();
    m.effective.mockRejectedValueOnce(apiError(500));
    renderPage();
    await screen.findByText("Unable to load model profiles");
    await user.click(screen.getByRole("button", { name: /retry|try again/i }));
    await screen.findByText("Feature flags");
  });

  it("edits every field of a new profile and saves a parsed payload", async () => {
    const user = userEvent.setup();
    m.upsert.mockResolvedValue(profile());
    renderPage();
    await screen.findByText("Feature flags");
    const first = <T,>(items: T[]) => items[0];
    await user.type(first(screen.getAllByPlaceholderText("Chat")), "Mine");
    const provider = first(screen.getAllByPlaceholderText("openai"));
    await user.clear(provider);
    await user.type(provider, "ollama");
    await user.type(first(screen.getAllByPlaceholderText("gpt-4o")), "llama3");
    await user.type(
      first(screen.getAllByPlaceholderText("openai (optional)")),
      "openai",
    );
    const defaults = screen.getAllByPlaceholderText("default");
    await user.type(defaults[0], "256");
    await user.type(defaults[1], "0.5");
    const boxes = screen.getAllByRole("checkbox");
    await user.click(boxes[0]);
    await user.click(boxes[1]);
    await user.click(boxes[2]);
    await user.type(
      first(screen.getAllByPlaceholderText("Describe this change")),
      "note",
    );
    await user.click(
      screen.getAllByRole("button", { name: "Create profile" })[0],
    );
    await waitFor(() =>
      expect(m.upsert).toHaveBeenCalledWith("chat", {
        profile_name: "Mine",
        provider_type: "ollama",
        base_model: "llama3",
        max_tokens: 256,
        temperature: 0.5,
        json_mode: true,
        streaming: false,
        fallback_provider_key: "openai",
        is_experimental: true,
        change_note: "note",
      }),
    );
  });

  it("falls back to the task label and null optionals on save", async () => {
    const user = userEvent.setup();
    m.upsert.mockResolvedValue(profile());
    renderPage();
    await screen.findByText("Feature flags");
    await user.type(screen.getAllByPlaceholderText("gpt-4o")[0], "gpt-x");
    await user.type(screen.getAllByPlaceholderText("default")[0], "abc");
    await user.type(screen.getAllByPlaceholderText("default")[1], "  ");
    await user.click(
      screen.getAllByRole("button", { name: "Create profile" })[0],
    );
    await waitFor(() =>
      expect(m.upsert).toHaveBeenCalledWith(
        "chat",
        expect.objectContaining({
          profile_name: "Chat",
          max_tokens: null,
          temperature: null,
          fallback_provider_key: null,
          change_note: null,
        }),
      ),
    );
  });

  it("shows validation issues and does not save", async () => {
    const user = userEvent.setup();
    m.validate.mockResolvedValue({
      valid: false,
      issues: [{ code: "bad", message: "Provider not allowed" }],
    });
    renderPage();
    await screen.findByText("Feature flags");
    await user.type(screen.getAllByPlaceholderText("gpt-4o")[0], "m");
    await user.click(
      screen.getAllByRole("button", { name: "Create profile" })[0],
    );
    expect(await screen.findByText("Provider not allowed")).toBeInTheDocument();
    expect(m.upsert).not.toHaveBeenCalled();
    await user.type(screen.getAllByPlaceholderText("gpt-4o")[0], "x");
    expect(screen.queryByText("Provider not allowed")).toBeNull();
  });

  it("surfaces save errors and shows the saving label", async () => {
    const user = userEvent.setup();
    m.upsert.mockRejectedValueOnce(apiError(422));
    renderPage();
    await screen.findByText("Feature flags");
    await user.type(screen.getAllByPlaceholderText("gpt-4o")[0], "m");
    await user.click(
      screen.getAllByRole("button", { name: "Create profile" })[0],
    );
    expect(await screen.findByText("user-422")).toBeInTheDocument();
    m.upsert.mockReturnValue(new Promise(() => {}));
    await user.click(
      screen.getAllByRole("button", { name: "Create profile" })[0],
    );
    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("removes an override through the confirm flow, with errors and pending state", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({ items: [profile()], total: 1 });
    m.del.mockRejectedValueOnce(apiError(500));
    renderPage();
    await screen.findByText("Feature flags");
    await user.click(screen.getByRole("button", { name: "Remove override" }));
    expect(screen.getByText("Revert to env default?")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Revert to env default?")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Remove override" }));
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("user-500")).toBeInTheDocument();
    expect(m.del).toHaveBeenCalledWith("chat");

    m.del.mockReturnValue(new Promise(() => {}));
    await user.click(screen.getByRole("button", { name: "Remove override" }));
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(m.del).toHaveBeenCalledTimes(2));
  });

  it("restricts non-admin users", () => {
    m.role = "member";
    renderPage();
    expect(screen.getByText("Model profiles restricted")).toBeInTheDocument();
    expect(m.effective).not.toHaveBeenCalled();
  });
});
