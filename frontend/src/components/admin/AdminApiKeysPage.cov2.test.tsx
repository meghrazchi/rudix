import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminApiKeysPage } from "@/components/admin/AdminApiKeysPage";
import { ApiClientError } from "@/lib/api/errors";
import { StepUpCancelledError } from "@/lib/auth/step-up";

const m = vi.hoisted(() => ({
  perms: new Set<string>(),
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  revoke: vi.fn(),
  rotate: vi.fn(),
}));

vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ hasPermission: (p: string) => m.perms.has(p) }),
}));
vi.mock("@/lib/auth/use-step-up", () => ({
  useStepUp: () => ({
    runWithStepUp: <T,>(fn: () => Promise<T>) => fn(),
    stepUpDialog: null,
  }),
}));
vi.mock("@/lib/api/api-keys", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/api-keys")>()),
  listApiKeys: () => m.list(),
  createApiKey: (p: unknown) => m.create(p),
  updateApiKey: (id: string, p: unknown) => m.update(id, p),
  revokeApiKey: (id: string) => m.revoke(id),
  rotateApiKey: (id: string) => m.rotate(id),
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

function key(over: Record<string, unknown> = {}) {
  return {
    id: "k1",
    name: "CI key",
    description: null,
    key_prefix: "rudix_ab",
    scopes: [],
    status: "active",
    last_used_at: null,
    expires_at: null,
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminApiKeysPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.perms = new Set(["api_keys:list", "api_keys:create", "api_keys:revoke"]);
  m.list.mockResolvedValue({ items: [key()] });
});

describe("AdminApiKeysPage cov2", () => {
  it("blocks users without api_keys:list", () => {
    m.perms = new Set();
    renderPage();
    expect(
      screen.getByText(
        "You need the api_keys:list permission to access this page.",
      ),
    ).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("shows loading then forbidden with request id, or generic error", async () => {
    m.list.mockRejectedValue(apiError(403, "req-7"));
    const first = renderPage();
    expect(screen.getByText("Loading API keys…")).toBeInTheDocument();
    await screen.findByText("You do not have access to API key management.");
    expect(screen.getByText(/req-7/)).toBeInTheDocument();
    first.unmount();
    m.list.mockRejectedValue(apiError(500));
    renderPage();
    expect(await screen.findByText("user-500")).toBeInTheDocument();
  });

  it("treats a missing items array as no keys", async () => {
    m.list.mockResolvedValue({});
    renderPage();
    await screen.findByText(/No active API keys\./);
  });

  it("renders active and revoked cards with dates, scopes and descriptions", async () => {
    m.list.mockResolvedValue({
      items: [
        key({
          description: "Used by CI",
          scopes: ["documents:read", "chat:write"],
          last_used_at: "2026-06-01T00:00:00Z",
          expires_at: "2027-01-02T00:00:00Z",
        }),
        key({ id: "k2", name: "Old", status: "revoked", scopes: ["x:y"] }),
      ],
    });
    renderPage();
    await screen.findByText("Used by CI");
    expect(screen.getByText("documents:read")).toBeInTheDocument();
    expect(screen.getByText(/Last used:/)).toBeInTheDocument();
    expect(screen.getByText(/Expires:/)).toBeInTheDocument();
    expect(screen.getByText("Never used")).toBeInTheDocument();
    expect(
      screen.getByText("Revoked", { selector: "span" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Revoked keys")).toBeInTheDocument();
    // revoked card exposes no action buttons
    const old = screen.getByText("Old").closest("div[class*='opacity-60']");
    expect(old).not.toBeNull();
    expect(within(old as HTMLElement).queryByRole("button")).toBeNull();
  });

  it("hides manage actions without create and revoke permissions", async () => {
    m.perms = new Set(["api_keys:list"]);
    m.list.mockResolvedValue({ items: [] });
    renderPage();
    await screen.findByText(/No active API keys\./);
    expect(screen.queryByRole("button", { name: "+ Create key" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Create one" })).toBeNull();
  });

  it("opens the create panel from the empty state and cancels", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({ items: [] });
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Create one" }));
    expect(screen.getByText("Create API Key")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Create API Key")).toBeNull();
  });

  it("creates a key with scopes and shows the one-time banner with copy", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "+ Create key" }),
    );
    expect(screen.getByRole("button", { name: "Create key" })).toBeDisabled();
    await user.type(
      screen.getByPlaceholderText("e.g. CI integration key"),
      " New ",
    );
    await user.type(screen.getByPlaceholderText("Optional description"), " d ");
    const docs = screen.getByRole("checkbox", { name: "Documents — read" });
    await user.click(docs);
    await user.click(docs);
    await user.click(docs);
    await user.click(screen.getByRole("checkbox", { name: "Chat — write" }));
    m.create.mockRejectedValueOnce(apiError(409));
    await user.click(screen.getByRole("button", { name: "Create key" }));
    expect(await screen.findByText("user-409")).toBeInTheDocument();
    m.create.mockRejectedValueOnce(new StepUpCancelledError());
    await user.click(screen.getByRole("button", { name: "Create key" }));
    await waitFor(() => expect(m.create).toHaveBeenCalledTimes(2));
    m.create.mockResolvedValueOnce({
      ...key(),
      raw_key: "rudix_secret",
      scopes: ["documents:read", "chat:write"],
    });
    await user.click(screen.getByRole("button", { name: "Create key" }));
    await waitFor(() =>
      expect(m.create).toHaveBeenLastCalledWith({
        name: "New",
        description: "d",
        scopes: ["documents:read", "chat:write"],
      }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("rudix_secret")).toBeInTheDocument();
    expect(
      within(dialog).getByText("documents:read, chat:write"),
    ).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Copy key" }));
    expect(writeText).toHaveBeenCalledWith("rudix_secret");
    expect(await within(dialog).findByText("Copied!")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes the panel without a banner when the create result is empty", async () => {
    const user = userEvent.setup();
    m.create.mockResolvedValue(undefined);
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "+ Create key" }),
    );
    await user.type(
      screen.getByPlaceholderText("e.g. CI integration key"),
      "X",
    );
    await user.click(screen.getByRole("button", { name: "Create key" }));
    await waitFor(() =>
      expect(screen.queryByText("Create API Key")).toBeNull(),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("resets the copied label after two seconds", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: vi.fn().mockResolvedValue(undefined) },
      configurable: true,
    });
    m.rotate.mockResolvedValue({ ...key(), raw_key: "rudix_t", scopes: [] });
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Rotate" }));
    await user.click(await screen.findByRole("button", { name: "Copy key" }));
    expect(await screen.findByText("Copied!")).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(2100);
    expect(await screen.findByText("Copy key")).toBeInTheDocument();
    vi.useRealTimers();
  });

  it("shows the saving label while creating", async () => {
    const user = userEvent.setup();
    m.create.mockReturnValue(new Promise(() => {}));
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "+ Create key" }),
    );
    await user.type(
      screen.getByPlaceholderText("e.g. CI integration key"),
      "X",
    );
    await user.click(screen.getByRole("button", { name: "Create key" }));
    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("creates a key without scopes: banner omits the scope line", async () => {
    const user = userEvent.setup();
    m.create.mockResolvedValue({ ...key(), raw_key: "rudix_k", scopes: [] });
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "+ Create key" }),
    );
    await user.type(
      screen.getByPlaceholderText("e.g. CI integration key"),
      "X",
    );
    await user.click(screen.getByRole("button", { name: "Create key" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByText(/Scopes:/)).toBeNull();
  });

  it("edits a key, with blank description as null, and surfaces errors", async () => {
    const user = userEvent.setup();
    m.list.mockResolvedValue({ items: [key({ description: "old" })] });
    m.update.mockRejectedValueOnce(apiError(422));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    expect(screen.getByText("Edit API Key")).toBeInTheDocument();
    expect(
      screen.queryByText("Scopes cannot be changed", { exact: false }),
    ).toBeNull();
    await user.clear(screen.getByPlaceholderText("Optional description"));
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("user-422")).toBeInTheDocument();
    m.update.mockResolvedValueOnce(key());
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(m.update).toHaveBeenLastCalledWith("k1", {
        name: "CI key",
        description: null,
      }),
    );
    await waitFor(() => expect(screen.queryByText("Edit API Key")).toBeNull());
  });

  it("closes the edit panel with the close button", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByText("Edit API Key")).toBeNull();
  });

  it("rotates a key and shows the new secret, or surfaces rotate errors", async () => {
    const user = userEvent.setup();
    m.rotate.mockResolvedValueOnce({
      ...key(),
      raw_key: "rudix_rot",
      scopes: [],
    });
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Rotate" }));
    expect(await screen.findByText("rudix_rot")).toBeInTheDocument();
    expect(m.rotate).toHaveBeenCalledWith("k1");
    await user.click(screen.getByRole("button", { name: "Done" }));

    m.rotate.mockRejectedValueOnce(apiError(500));
    await user.click(screen.getByRole("button", { name: "Rotate" }));
    await waitFor(() => expect(m.rotate).toHaveBeenCalledTimes(2));
  });

  it("revokes after confirmation and handles failures and cancellation", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Revoke" }));
    let dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("Revoke “CI key”?")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Revoke" }));
    dialog = screen.getByRole("dialog");
    m.revoke.mockRejectedValueOnce(apiError(500));
    await user.click(
      within(dialog).getByRole("button", { name: "Revoke key" }),
    );
    expect(await within(dialog).findByText("user-500")).toBeInTheDocument();
    m.revoke.mockRejectedValueOnce(new StepUpCancelledError());
    await user.click(
      within(dialog).getByRole("button", { name: "Revoke key" }),
    );
    await waitFor(() => expect(m.revoke).toHaveBeenCalledTimes(2));
    m.revoke.mockReturnValueOnce(new Promise(() => {}));
    await user.click(
      within(dialog).getByRole("button", { name: "Revoke key" }),
    );
    expect(
      await within(dialog).findByRole("button", { name: "Revoking…" }),
    ).toBeDisabled();
  });

  it("closes the revoke dialog after a successful revoke", async () => {
    const user = userEvent.setup();
    m.revoke.mockResolvedValue(undefined);
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Revoke" }));
    await user.click(screen.getByRole("button", { name: "Revoke key" }));
    await waitFor(() => expect(m.revoke).toHaveBeenCalledWith("k1"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
