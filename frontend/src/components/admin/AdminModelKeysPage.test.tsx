import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminModelKeysPage } from "@/components/admin/AdminModelKeysPage";
import { ApiClientError } from "@/lib/api/errors";
import type { SessionState } from "@/lib/auth-session";
import type {
  ModelCredentialList,
  ModelCredentialSummary,
} from "@/lib/schemas/model-credentials";

const api = vi.hoisted(() => ({
  listModelCredentials: vi.fn(),
  setModelCredential: vi.fn(),
  verifyModelCredential: vi.fn(),
  revokeModelCredential: vi.fn(),
  updateModelCredentialPolicy: vi.fn(),
  reauthenticate: vi.fn(),
}));
vi.mock("@/lib/api/org-embedding", () => ({
  getOrgEmbedding: vi.fn(() => new Promise(() => {})),
  changeOrgEmbedding: vi.fn(),
}));
const auth = vi.hoisted(() => ({
  state: { status: "authenticated", session: null } as SessionState,
}));
const stepUp = vi.hoisted(() => ({
  runWithStepUp: vi.fn(<T,>(action: () => Promise<T>) => action()),
}));

vi.mock("@/lib/api/model-credentials", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/model-credentials")>()),
  ...api,
}));
vi.mock("@/lib/use-permissions", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/use-permissions")>();
  return {
    ...actual,
    usePermissions: () =>
      perms.only
        ? { hasPermission: (permission: string) => perms.only!.has(permission) }
        : actual.usePermissions(),
  };
});
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: auth.state,
    setAuthenticatedSession: vi.fn(),
    signOut: vi.fn(),
  }),
}));
vi.mock("@/lib/auth/use-step-up", () => ({
  useStepUp: () => ({
    runWithStepUp: stepUp.runWithStepUp,
    stepUpDialog: <div data-testid="step-up-slot" />,
  }),
}));

const perms = vi.hoisted(() => ({ only: null as Set<string> | null }));

const SECRET = "sk-test-SECRETVALUE1234567890";

function summary(
  overrides: Partial<ModelCredentialSummary> = {},
): ModelCredentialSummary {
  return {
    provider: "openai",
    label: "Production",
    last4: "7890",
    status: "active",
    base_url: null,
    last_verified_at: "2026-12-01T10:00:00Z",
    last_used_at: null,
    last_error_code: null,
    version: 1,
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
    ...overrides,
  };
}

function list(
  overrides: Partial<ModelCredentialList> = {},
): ModelCredentialList {
  return {
    items: [summary()],
    own_keys_only: false,
    platform_key_fallback_enabled: true,
    ...overrides,
  };
}

function apiError(
  status: number,
  code: string,
  details: unknown = null,
): ApiClientError {
  return new ApiClientError({
    status,
    code,
    message: "backend message that must not be shown",
    details,
    requestId: "req-1",
    userMessage: "user",
    actionMessage: null,
    retryable: false,
  });
}

function setRole(role: string) {
  auth.state = {
    status: "authenticated",
    session: {
      userId: "u1",
      email: "o@example.com",
      role,
      organizationId: "org-1",
      organizationName: "Org",
      accessToken: "t",
    },
  } as SessionState;
}

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AdminModelKeysPage />
    </QueryClientProvider>,
  );
}

async function openSetDialog(name: RegExp, user = userEvent.setup()) {
  await user.click(await screen.findByRole("button", { name }));
  return screen.findByRole("dialog");
}

beforeEach(() => {
  vi.clearAllMocks();
  perms.only = null;
  stepUp.runWithStepUp.mockImplementation((action) => action());
  setRole("owner");
  api.listModelCredentials.mockResolvedValue(list());
});

describe("AdminModelKeysPage states", () => {
  it("shows the forbidden state, and makes no request, for a non-owner", async () => {
    setRole("admin");
    renderPage();
    expect(
      await screen.findByText("Owners only", { exact: false }),
    ).toBeInTheDocument();
    expect(api.listModelCredentials).not.toHaveBeenCalled();
  });

  it("shows the forbidden state when the API answers 403", async () => {
    api.listModelCredentials.mockRejectedValue(apiError(403, "forbidden"));
    renderPage();
    expect(await screen.findByText("Owners only")).toBeInTheDocument();
  });

  it("shows a loading state first", async () => {
    api.listModelCredentials.mockReturnValue(new Promise(() => {}));
    renderPage();
    expect(await screen.findByText("Loading model keys...")).toBeVisible();
  });

  it("explains when organization keys are not enabled (404)", async () => {
    api.listModelCredentials.mockRejectedValue(apiError(404, "not_found"));
    renderPage();
    expect(
      await screen.findByText("Organization model keys are not enabled"),
    ).toBeInTheDocument();
  });

  it("shows an error with a retry", async () => {
    const user = userEvent.setup();
    api.listModelCredentials.mockRejectedValueOnce(apiError(503, "x"));
    renderPage();
    expect(
      await screen.findByText("Could not load model keys"),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Production")).toBeInTheDocument();
  });

  it("shows the rate-limit state on 429", async () => {
    api.listModelCredentials.mockRejectedValue(apiError(429, "rate_limited"));
    renderPage();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("shows the empty hint and a Set action per provider", async () => {
    api.listModelCredentials.mockResolvedValue(list({ items: [] }));
    renderPage();
    expect(await screen.findByText(/No keys set yet/)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /Set key/ })).toHaveLength(4);
    expect(screen.getAllByText("Not set")).toHaveLength(4);
    expect(
      screen.getByRole("heading", { name: "Rerank API" }),
    ).toBeInTheDocument();
  });
});

describe("provider cards", () => {
  it("shows label, masked last four, and times, never a secret", async () => {
    api.listModelCredentials.mockResolvedValue(
      list({
        items: [
          summary({ last_used_at: "2026-12-02T09:00:00Z" }),
          summary({
            provider: "anthropic",
            status: "invalid",
            label: "Old",
            last_verified_at: null,
          }),
        ],
      }),
    );
    renderPage();
    const openai = await screen.findByRole("article", { name: "OpenAI" });
    expect(within(openai).getByText("••••7890")).toBeInTheDocument();
    expect(within(openai).getByText("Production")).toBeInTheDocument();
    expect(within(openai).getByText("Active")).toBeInTheDocument();
    expect(within(openai).queryByText("Never")).not.toBeInTheDocument();
    const anthropic = screen.getByRole("article", { name: "Anthropic" });
    expect(within(anthropic).getByText("Invalid")).toBeInTheDocument();
    expect(within(anthropic).getAllByText("Never")).toHaveLength(2);
    expect(
      within(anthropic).getByText(/provider rejected this key/),
    ).toBeInTheDocument();
    expect(screen.getByRole("article", { name: "Gemini" })).toHaveTextContent(
      "No organization key",
    );
  });

  it("tolerates an unparseable date", async () => {
    api.listModelCredentials.mockResolvedValue(
      list({ items: [summary({ last_verified_at: "not a date" })] }),
    );
    renderPage();
    const openai = await screen.findByRole("article", { name: "OpenAI" });
    expect(within(openai).getAllByText("Never")).toHaveLength(2);
  });
});

describe("set and rotate", () => {
  it("validates the form without calling the API", async () => {
    const user = userEvent.setup();
    api.listModelCredentials.mockResolvedValue(list({ items: [] }));
    renderPage();
    const dialog = await openSetDialog(/Set key OpenAI/, user);
    await user.type(within(dialog).getByLabelText("API key"), "short");
    await user.type(
      within(dialog).getByLabelText("Base URL (optional)"),
      "http://x",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Verify and save" }),
    );
    expect(
      await within(dialog).findByText("Enter the full API key."),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("Enter a label.")).toBeInTheDocument();
    expect(
      within(dialog).getByText("Enter an https address or leave this empty."),
    ).toBeInTheDocument();
    expect(api.setModelCredential).not.toHaveBeenCalled();
  });

  it("masks the key input and never fills it again", async () => {
    const user = userEvent.setup();
    renderPage();
    const dialog = await openSetDialog(/Rotate key OpenAI/, user);
    const input = within(dialog).getByLabelText("API key");
    expect(input).toHaveAttribute("type", "password");
    expect(input).toHaveAttribute("autocomplete", "new-password");
    expect(input).toHaveValue("");
    expect(within(dialog).getByLabelText("Label")).toHaveValue("Production");
  });

  it("sets a key through step-up and re-auth wrappers, then refreshes", async () => {
    const user = userEvent.setup();
    api.listModelCredentials.mockResolvedValue(list({ items: [] }));
    api.setModelCredential.mockResolvedValue({
      outcome: "set",
      credential: summary(),
    });
    renderPage();
    const dialog = await openSetDialog(/Set key OpenAI/, user);
    await user.type(within(dialog).getByLabelText("API key"), ` ${SECRET} `);
    await user.type(within(dialog).getByLabelText("Label"), "Production");
    await user.type(
      within(dialog).getByLabelText("Base URL (optional)"),
      "https://api.openai.com",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Verify and save" }),
    );
    await waitFor(() =>
      expect(api.setModelCredential).toHaveBeenCalledTimes(1),
    );
    expect(api.setModelCredential).toHaveBeenCalledWith(
      {
        provider: "openai",
        apiKey: SECRET,
        label: "Production",
        baseUrl: "https://api.openai.com",
      },
      null,
    );
    expect(stepUp.runWithStepUp).toHaveBeenCalled();
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(api.listModelCredentials).toHaveBeenCalledTimes(2);
  });

  it("asks for the password on reauth_required, then retries with the token", async () => {
    const user = userEvent.setup();
    api.setModelCredential
      .mockRejectedValueOnce(apiError(403, "reauth_required"))
      .mockResolvedValueOnce({ outcome: "rotated", credential: summary() });
    api.reauthenticate.mockResolvedValue({
      reauth_token: "reauth-1",
      expires_in: 300,
    });
    renderPage();
    const dialog = await openSetDialog(/Rotate key OpenAI/, user);
    await user.type(within(dialog).getByLabelText("API key"), SECRET);
    await user.click(
      within(dialog).getByRole("button", { name: "Verify and save" }),
    );
    const reauth = await screen.findByRole("dialog", {
      name: "Confirm your password",
    });
    await user.type(within(reauth).getByLabelText("Password"), "pw-123");
    await user.click(within(reauth).getByRole("button", { name: "Confirm" }));
    await waitFor(() =>
      expect(api.setModelCredential).toHaveBeenCalledTimes(2),
    );
    expect(api.reauthenticate).toHaveBeenCalledWith("pw-123");
    expect(api.setModelCredential.mock.calls[1][1]).toBe("reauth-1");
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
  });

  it("keeps the key dialog open and clears the key when re-auth is cancelled", async () => {
    const user = userEvent.setup();
    api.setModelCredential.mockRejectedValue(apiError(403, "reauth_required"));
    renderPage();
    const dialog = await openSetDialog(/Rotate key OpenAI/, user);
    await user.type(within(dialog).getByLabelText("API key"), SECRET);
    await user.click(
      within(dialog).getByRole("button", { name: "Verify and save" }),
    );
    const reauth = await screen.findByRole("dialog", {
      name: "Confirm your password",
    });
    await user.click(within(reauth).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.getAllByRole("dialog")).toHaveLength(1));
    expect(screen.getByLabelText("API key")).toHaveValue("");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it.each([
    [
      apiError(422, "verification_failed", { reason: "invalid_key" }),
      "The provider did not accept this key.",
    ],
    [
      apiError(422, "verification_failed", { reason: "insufficient_quota" }),
      "The key works but its account has no quota left.",
    ],
    [
      apiError(429, "rate_limited"),
      "Too many changes or checks. Wait a moment and try again.",
    ],
    [
      apiError(403, "step_up_requires_mfa"),
      "Set up two-step verification in your security settings to do this.",
    ],
    [apiError(403, "forbidden"), "You are not allowed to do this."],
    [apiError(404, "not_found"), "Organization model keys are not enabled."],
    [apiError(409, "conflict"), "Another change is in progress. Try again."],
    [
      apiError(422, "validation_error"),
      "The details were not accepted. Check them and try again.",
    ],
    [
      apiError(503, "encryption_unavailable"),
      "Model keys cannot be stored right now. Try again later.",
    ],
    [
      apiError(0, "network_error"),
      "Network error. Check your connection and try again.",
    ],
    [
      apiError(500, "x", { reason: "something_new" }),
      "Something went wrong. Try again.",
    ],
    [new Error(`boom ${SECRET}`), "Something went wrong. Try again."],
  ])("shows a safe message for a failed set (%#)", async (error, message) => {
    const user = userEvent.setup();
    api.setModelCredential.mockRejectedValue(error);
    renderPage();
    const dialog = await openSetDialog(/Rotate key OpenAI/, user);
    await user.type(within(dialog).getByLabelText("API key"), SECRET);
    await user.click(
      within(dialog).getByRole("button", { name: "Verify and save" }),
    );
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(message);
    expect(document.body.textContent).not.toContain(SECRET);
    expect(document.body.textContent).not.toContain("backend message");
    expect(within(dialog).getByLabelText("API key")).toHaveValue("");
  });

  it("closes the dialog on cancel", async () => {
    const user = userEvent.setup();
    renderPage();
    const dialog = await openSetDialog(/Rotate key OpenAI/, user);
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("verify", () => {
  it("shows success", async () => {
    const user = userEvent.setup();
    api.verifyModelCredential.mockResolvedValue({
      verified: true,
      reason: null,
      credential: summary(),
    });
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: /Verify OpenAI/ }),
    );
    expect(
      await screen.findByText("The provider accepted the key."),
    ).toBeInTheDocument();
    expect(api.verifyModelCredential).toHaveBeenCalledWith("openai");
  });

  it("shows the reason code of a failed verification", async () => {
    const user = userEvent.setup();
    api.verifyModelCredential.mockResolvedValue({
      verified: false,
      reason: "insufficient_quota",
      credential: summary(),
    });
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: /Verify OpenAI/ }),
    );
    expect(
      await screen.findByText(
        "The key works but its account has no quota left.",
      ),
    ).toBeInTheDocument();
  });

  it("falls back to a generic failure without a reason", async () => {
    const user = userEvent.setup();
    api.verifyModelCredential.mockResolvedValue({
      verified: false,
      credential: summary(),
    });
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: /Verify OpenAI/ }),
    );
    expect(await screen.findByText("Verification failed.")).toBeInTheDocument();
  });

  it("shows a reason carried by a failed request, or a generic error", async () => {
    const user = userEvent.setup();
    api.verifyModelCredential
      .mockRejectedValueOnce(
        apiError(422, "verification_failed", { reason: "network" }),
      )
      .mockRejectedValueOnce(apiError(429, "rate_limited"));
    renderPage();
    const button = await screen.findByRole("button", { name: /Verify OpenAI/ });
    await user.click(button);
    expect(
      await screen.findByText(/The provider could not be reached/),
    ).toBeInTheDocument();
    await user.click(button);
    expect(
      await screen.findByText("Verification could not run. Try again."),
    ).toBeInTheDocument();
  });
});

describe("remove", () => {
  it("revokes after confirmation and refreshes", async () => {
    const user = userEvent.setup();
    api.revokeModelCredential.mockResolvedValue(undefined);
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: /Remove OpenAI/ }),
    );
    const dialog = await screen.findByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Remove key" }),
    );
    await waitFor(() =>
      expect(api.revokeModelCredential).toHaveBeenCalledWith("openai", null),
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(api.listModelCredentials).toHaveBeenCalledTimes(2);
  });

  it("cancels without revoking", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: /Remove OpenAI/ }),
    );
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(api.revokeModelCredential).not.toHaveBeenCalled();
  });

  it("shows a safe error and stays open when revoking fails", async () => {
    const user = userEvent.setup();
    api.revokeModelCredential.mockRejectedValue(apiError(429, "rate_limited"));
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: /Remove OpenAI/ }),
    );
    const dialog = await screen.findByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Remove key" }),
    );
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Too many changes or checks",
    );
  });

  it("stays quiet when re-auth is cancelled", async () => {
    const user = userEvent.setup();
    api.revokeModelCredential.mockRejectedValue(
      apiError(403, "reauth_required"),
    );
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: /Remove OpenAI/ }),
    );
    const dialog = await screen.findByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Remove key" }),
    );
    const reauth = await screen.findByRole("dialog", {
      name: "Confirm your password",
    });
    await user.click(within(reauth).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.getAllByRole("dialog")).toHaveLength(1));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: "Remove key",
      }),
    ).toBeEnabled();
  });
});

describe("own keys only", () => {
  it("explains and toggles the policy", async () => {
    const user = userEvent.setup();
    api.updateModelCredentialPolicy.mockResolvedValue({
      own_keys_only: true,
      platform_key_fallback_enabled: true,
    });
    renderPage();
    const toggle = await screen.findByRole("switch", {
      name: "Use only our own keys",
    });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(toggle).toHaveAccessibleDescription(
      /stop working until you add a key/,
    );
    await user.click(toggle);
    await waitFor(() =>
      expect(api.updateModelCredentialPolicy).toHaveBeenCalledWith(true),
    );
  });

  it("shows a safe error when the policy change fails, and the no-platform note", async () => {
    const user = userEvent.setup();
    api.listModelCredentials.mockResolvedValue(
      list({ own_keys_only: true, platform_key_fallback_enabled: false }),
    );
    api.updateModelCredentialPolicy.mockRejectedValue(
      apiError(429, "rate_limited"),
    );
    renderPage();
    const toggle = await screen.findByRole("switch");
    expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText(/no platform keys/)).toBeInTheDocument();
    await user.click(toggle);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Too many changes or checks",
    );
  });

  it("hides actions and disables the switch without the manage permission", async () => {
    perms.only = new Set(["model_credentials:view"]);
    renderPage();
    expect(await screen.findByText("Production")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", {
        name: /Rotate key|Set key|Verify|Remove/,
      }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("switch")).toBeDisabled();
  });
});
