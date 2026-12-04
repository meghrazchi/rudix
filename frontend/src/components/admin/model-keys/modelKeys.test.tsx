import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  modelKeyErrorKey,
  knownReason,
} from "@/components/admin/model-keys/errors";
import { ModelKeySourceHint } from "@/components/admin/model-keys/ModelKeySourceHint";
import { ReauthPasswordDialog } from "@/components/admin/model-keys/ReauthPasswordDialog";
import {
  ReauthCancelledError,
  isReauthCancelledError,
  isReauthRequiredError,
  useReauth,
} from "@/components/admin/model-keys/useReauth";
import { ApiClientError } from "@/lib/api/errors";

const api = vi.hoisted(() => ({
  listModelCredentials: vi.fn(),
  reauthenticate: vi.fn(),
}));
const perms = vi.hoisted(() => ({ view: true }));

vi.mock("@/lib/api/model-credentials", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/model-credentials")>()),
  ...api,
}));
vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ hasPermission: () => perms.view }),
}));

function err(status: number, code: string, details: unknown = null) {
  return new ApiClientError({
    status,
    code,
    message: "m",
    details,
    requestId: null,
    userMessage: "u",
    actionMessage: null,
    retryable: false,
  });
}

function item(provider: string, status = "active") {
  return { provider, label: "L", last4: "4321", status };
}

function wrap(ui: React.ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  perms.view = true;
});

describe("errors", () => {
  it("maps statuses and codes to translation keys", () => {
    expect(modelKeyErrorKey("x")).toBe("generic");
    expect(modelKeyErrorKey(err(0, "network_error"))).toBe("network");
    expect(modelKeyErrorKey(err(429, "rate_limited"))).toBe("rateLimited");
    expect(modelKeyErrorKey(err(403, "step_up_requires_mfa"))).toBe(
      "requiresMfa",
    );
    expect(modelKeyErrorKey(err(403, "reauth_required"))).toBe("forbidden");
    expect(modelKeyErrorKey(err(404, "x"))).toBe("notEnabled");
    expect(modelKeyErrorKey(err(409, "x"))).toBe("conflict");
    expect(modelKeyErrorKey(err(422, "x"))).toBe("validation");
    expect(modelKeyErrorKey(err(503, "x"))).toBe("unavailable");
    expect(modelKeyErrorKey(err(500, "x"))).toBe("generic");
  });

  it("only accepts known verification reasons", () => {
    expect(knownReason(err(422, "x", { reason: "network" }))).toBe("network");
    expect(knownReason(err(422, "x", { reason: "<script>" }))).toBeNull();
    expect(knownReason(err(422, "x"))).toBeNull();
  });
});

describe("ModelKeySourceHint", () => {
  it("shows the organization key", async () => {
    api.listModelCredentials.mockResolvedValue({
      items: [item("openai")],
      own_keys_only: false,
      platform_key_fallback_enabled: true,
    });
    wrap(<ModelKeySourceHint provider="openai" />);
    expect(
      await screen.findByText("Key: your organization key ••••4321"),
    ).toBeInTheDocument();
  });

  it("blocks with a replace message when the own key is invalid", async () => {
    api.listModelCredentials.mockResolvedValue({
      items: [item("openai", "invalid")],
      own_keys_only: false,
      platform_key_fallback_enabled: true,
    });
    wrap(<ModelKeySourceHint provider="openai" className="x" />);
    expect(await screen.findByText(/invalid, calls are blocked/)).toHaveClass(
      "x",
    );
  });

  it("shows the platform key when no own key and fallback is on", async () => {
    api.listModelCredentials.mockResolvedValue({
      items: [],
      own_keys_only: false,
      platform_key_fallback_enabled: true,
    });
    wrap(<ModelKeySourceHint provider="openai" />);
    expect(await screen.findByText("Key: platform key")).toBeInTheDocument();
  });

  it("warns when the platform fallback is disabled", async () => {
    api.listModelCredentials.mockResolvedValue({
      items: [],
      own_keys_only: false,
      platform_key_fallback_enabled: false,
    });
    wrap(<ModelKeySourceHint provider="openai" />);
    expect(await screen.findByText(/calls will fail/)).toBeInTheDocument();
  });

  it("warns when only own keys are allowed and none is set", async () => {
    api.listModelCredentials.mockResolvedValue({
      items: [],
      own_keys_only: true,
      platform_key_fallback_enabled: true,
    });
    wrap(<ModelKeySourceHint provider="gemini" />);
    expect(
      await screen.findByText(/none \(own keys only\)/),
    ).toBeInTheDocument();
  });

  it("renders nothing for other providers, non-owners, and errors", async () => {
    const { container, rerender } = wrap(
      <ModelKeySourceHint provider="ollama" />,
    );
    expect(container).toBeEmptyDOMElement();
    perms.view = false;
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <ModelKeySourceHint provider="openai" />
      </QueryClientProvider>,
    );
    expect(container).toBeEmptyDOMElement();
    expect(api.listModelCredentials).not.toHaveBeenCalled();
    perms.view = true;
    api.listModelCredentials.mockRejectedValue(err(403, "forbidden"));
    const second = wrap(<ModelKeySourceHint provider={null} />);
    expect(second.container).toBeEmptyDOMElement();
    const third = wrap(<ModelKeySourceHint provider="openai" />);
    await waitFor(() => expect(api.listModelCredentials).toHaveBeenCalled());
    expect(third.container).toBeEmptyDOMElement();
  });
});

describe("ReauthPasswordDialog", () => {
  it("returns the token on success", async () => {
    const user = userEvent.setup();
    const onDone = vi.fn();
    api.reauthenticate.mockResolvedValue({
      reauth_token: "t1",
      expires_in: 300,
    });
    render(<ReauthPasswordDialog onDone={onDone} />);
    await user.type(screen.getByLabelText("Password"), "pw");
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(onDone).toHaveBeenCalledWith("t1"));
  });

  it("requires a password", async () => {
    const user = userEvent.setup();
    render(<ReauthPasswordDialog onDone={vi.fn()} />);
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("Enter your password.")).toBeInTheDocument();
    expect(api.reauthenticate).not.toHaveBeenCalled();
  });

  it.each([
    [err(401, "invalid_password"), "That password is not correct."],
    [
      err(423, "account_locked"),
      "The account is temporarily locked. Try again later.",
    ],
    [
      err(429, "rate_limited"),
      "Too many attempts. Wait a moment and try again.",
    ],
    [
      err(409, "reauth_unavailable"),
      "This account has no password. Set up two-step verification in your security settings.",
    ],
    [err(500, "x"), "Could not confirm. Try again."],
    [new Error("boom"), "Could not confirm. Try again."],
  ])(
    "shows a safe error and clears the password (%#)",
    async (error, message) => {
      const user = userEvent.setup();
      api.reauthenticate.mockRejectedValue(error);
      render(<ReauthPasswordDialog onDone={vi.fn()} />);
      await user.type(screen.getByLabelText("Password"), "pw");
      await user.click(screen.getByRole("button", { name: "Confirm" }));
      expect(await screen.findByRole("alert")).toHaveTextContent(message);
      expect(screen.getByLabelText("Password")).toHaveValue("");
    },
  );

  it("cancels with a null token", async () => {
    const user = userEvent.setup();
    const onDone = vi.fn();
    render(<ReauthPasswordDialog onDone={onDone} />);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onDone).toHaveBeenCalledWith(null);
  });
});

describe("useReauth", () => {
  function Probe({
    action,
  }: {
    action: (token: string | null) => Promise<string>;
  }) {
    const { runWithReauth, reauthDialog } = useReauth();
    return (
      <div>
        <button
          type="button"
          onClick={() => {
            void runWithReauth(action).then(
              (value) => (document.title = value),
              (error: Error) => (document.title = error.name),
            );
          }}
        >
          run
        </button>
        {reauthDialog}
      </div>
    );
  }

  it("passes results and other errors through untouched", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<Probe action={async () => "ok"} />);
    await user.click(screen.getByRole("button", { name: "run" }));
    await waitFor(() => expect(document.title).toBe("ok"));
    unmount();
    render(<Probe action={() => Promise.reject(err(500, "x"))} />);
    await user.click(screen.getByRole("button", { name: "run" }));
    await waitFor(() => expect(document.title).toBe("ApiClientError"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("rejects ReauthCancelledError when the prompt is cancelled", async () => {
    const user = userEvent.setup();
    render(
      <Probe action={() => Promise.reject(err(403, "reauth_required"))} />,
    );
    await user.click(screen.getByRole("button", { name: "run" }));
    await user.click(await screen.findByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(document.title).toBe("ReauthCancelledError"));
  });

  it("retries once with the token", async () => {
    const user = userEvent.setup();
    api.reauthenticate.mockResolvedValue({
      reauth_token: "t9",
      expires_in: 300,
    });
    const action = vi
      .fn()
      .mockRejectedValueOnce(err(403, "reauth_required"))
      .mockResolvedValueOnce("done");
    render(<Probe action={action} />);
    await user.click(screen.getByRole("button", { name: "run" }));
    await user.type(await screen.findByLabelText("Password"), "pw");
    await user.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(document.title).toBe("done"));
    expect(action.mock.calls).toEqual([[null], ["t9"]]);
  });

  it("recognises its errors", () => {
    expect(isReauthCancelledError(new ReauthCancelledError())).toBe(true);
    expect(isReauthCancelledError(new Error())).toBe(false);
    expect(isReauthRequiredError(err(403, "reauth_required"))).toBe(true);
    expect(isReauthRequiredError(err(403, "forbidden"))).toBe(false);
    expect(isReauthRequiredError(new Error())).toBe(false);
  });
});
