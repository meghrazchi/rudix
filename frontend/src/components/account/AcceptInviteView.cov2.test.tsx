import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiClientError } from "@/lib/api/errors";

const state = vi.hoisted(() => ({
  token: "invite-token" as string | null,
  replace: vi.fn(),
  accept: vi.fn(),
  login: vi.fn(),
  suspendOn: null as Promise<void> | null,
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: state.replace, push: vi.fn() }),
  useSearchParams: () => {
    if (state.suspendOn) throw state.suspendOn;
    return {
      get: (key: string) => (key === "token" ? state.token : null),
    };
  },
}));
vi.mock("@/lib/api/team-invitations", () => ({
  acceptInvitation: state.accept,
}));
vi.mock("@/lib/auth-login", () => ({ startLoginSession: state.login }));

import { AcceptInviteView } from "@/components/account/AcceptInviteView";

function apiError(status: number, message: string, details: unknown = null) {
  return new ApiClientError({
    status,
    code: "error" as never,
    message,
    details,
    requestId: "req-7",
    userMessage: message,
    actionMessage: null,
    retryable: false,
  });
}

async function submit(password = "password123") {
  await userEvent.type(
    await screen.findByPlaceholderText("Min 8 characters"),
    password,
  );
  await userEvent.type(
    screen.getByPlaceholderText("Repeat password"),
    password,
  );
  await userEvent.click(
    screen.getByRole("button", { name: "Accept & set password" }),
  );
}

const accepted = {
  accepted: true,
  email: "new@example.com",
  role: "member",
  organization_name: "Acme",
  existing_account: false,
  password_set: true,
};

beforeEach(() => {
  state.token = "invite-token";
  state.replace.mockReset();
  state.accept.mockReset();
  state.login.mockReset();
  state.suspendOn = null;
});

describe("AcceptInviteView", () => {
  it("shows the loading fallback while the search params suspend", async () => {
    let release: () => void = () => undefined;
    state.suspendOn = new Promise<void>((resolve) => {
      release = resolve;
    });
    render(<AcceptInviteView />);
    expect(screen.getByText("Loading…")).toBeInTheDocument();
    state.suspendOn = null;
    release();
    expect(
      await screen.findByPlaceholderText("Min 8 characters"),
    ).toBeInTheDocument();
  });

  it("toggles the password visibility for both fields", async () => {
    render(<AcceptInviteView />);
    const password = await screen.findByPlaceholderText("Min 8 characters");
    const confirm = screen.getByPlaceholderText("Repeat password");
    expect(password).toHaveAttribute("type", "password");
    await userEvent.click(
      screen.getByRole("button", { name: "Show password" }),
    );
    expect(password).toHaveAttribute("type", "text");
    expect(confirm).toHaveAttribute("type", "text");
    await userEvent.click(
      screen.getByRole("button", { name: "Hide password" }),
    );
    expect(password).toHaveAttribute("type", "password");
  });

  it("shows the invalid state without a token", async () => {
    state.token = null;
    render(<AcceptInviteView />);
    expect(await screen.findByText("Invalid invitation")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Sign in" })).toBeNull();
  });

  it("shows validation errors without calling the API", async () => {
    render(<AcceptInviteView />);
    await userEvent.type(
      await screen.findByPlaceholderText("Min 8 characters"),
      "short",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Accept & set password" }),
    );
    expect(
      (await screen.findAllByText("Password must be at least 8 characters"))
        .length,
    ).toBeGreaterThan(0);
    expect(state.accept).not.toHaveBeenCalled();
  });

  it("explains an existing account that keeps its password", async () => {
    state.accept.mockResolvedValue({ ...accepted, existing_account: true });
    render(<AcceptInviteView />);
    await submit();
    expect(await screen.findByText("Invitation accepted")).toBeInTheDocument();
    expect(screen.getByText(/open Acme\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute(
      "href",
      "/login",
    );
    expect(state.login).not.toHaveBeenCalled();
  });

  it("handles an existing account without an organization name", async () => {
    state.accept.mockResolvedValue({
      ...accepted,
      existing_account: true,
      organization_name: null,
    });
    render(<AcceptInviteView />);
    await submit();
    expect(
      await screen.findByText(
        "You already have a Rudix account, so your password was not changed. Sign in with your existing password.",
      ),
    ).toBeInTheDocument();
  });

  it("shows success with and without an organization when sign-in fails", async () => {
    state.accept.mockResolvedValue(accepted);
    state.login.mockRejectedValue(new Error("403"));
    const first = render(<AcceptInviteView />);
    await submit();
    expect(
      await screen.findByText(/You’ve joined Acme as member\./),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Sign in to continue" }),
    ).toBeInTheDocument();
    first.unmount();

    state.accept.mockResolvedValue({ ...accepted, organization_name: null });
    render(<AcceptInviteView />);
    await submit();
    expect(
      await screen.findByText(/joined the organization as member\./),
    ).toBeInTheDocument();
  });

  it("lists password policy violations and stays on the form", async () => {
    state.accept.mockRejectedValue(
      Object.assign(
        apiError(400, "policy", { violations: ["too_short", "breached"] }),
        {
          code: "password_policy_failed",
        },
      ),
    );
    render(<AcceptInviteView />);
    await submit();
    const alert = await screen.findByRole("alert");
    expect(alert.querySelectorAll("li")).toHaveLength(2);
    expect(
      screen.getByRole("button", { name: "Accept & set password" }),
    ).toBeEnabled();
  });

  it.each([
    [409, "x", "Already accepted"],
    [410, "token expired", "Invitation expired"],
    [410, "Invitation was REVOKED", "Invitation revoked"],
    [404, "x", "Invalid invitation"],
  ])("maps HTTP %i (%s) to %s", async (status, message, title) => {
    state.accept.mockRejectedValue(apiError(status, message));
    render(<AcceptInviteView />);
    await submit();
    expect(await screen.findByText(title)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Sign in" }) !== null).toBe(
      status === 409,
    );
  });

  it("shows a generic error for unexpected failures", async () => {
    state.accept.mockRejectedValue(new Error("network down"));
    render(<AcceptInviteView />);
    await submit();
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Something went wrong. Please try again.",
    );
  });

  it("shows a rate limit error for 429 responses", async () => {
    state.accept.mockRejectedValue(
      apiError(429, "slow", { retry_after_seconds: 12 }),
    );
    render(<AcceptInviteView />);
    await submit();
    expect(
      await screen.findByText(/Try again in 12 seconds/),
    ).toBeInTheDocument();
  });
});
