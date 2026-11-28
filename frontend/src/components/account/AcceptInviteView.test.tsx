import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiClientError } from "@/lib/api/errors";

const state = vi.hoisted(() => ({
  token: "invite-token" as string | null,
  replace: vi.fn(),
  accept: vi.fn(),
  login: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: state.replace, push: vi.fn() }),
  useSearchParams: () => ({
    get: (key: string) => (key === "token" ? state.token : null),
  }),
}));
vi.mock("@/lib/api/team-invitations", () => ({
  acceptInvitation: state.accept,
}));
vi.mock("@/lib/auth-login", () => ({ startLoginSession: state.login }));

import AcceptInvitePage from "@/app/[locale]/(public)/(account)/accept-invite/page";

function apiError(status: number, message: string, details: unknown = null) {
  return new ApiClientError({
    status,
    code:
      details && typeof details === "object" && "code" in details
        ? String((details as { code: unknown }).code)
        : "error",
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
});

describe("accept-invite page", () => {
  it("sets the password and signs in", async () => {
    state.accept.mockResolvedValue(accepted);
    state.login.mockResolvedValue({ userId: "u", accessToken: "t" });
    render(<AcceptInvitePage />);
    await submit();
    await vi.waitFor(() =>
      expect(state.replace).toHaveBeenCalledWith("/dashboard"),
    );
    expect(state.accept).toHaveBeenCalledWith("invite-token", "password123");
  });

  it("shows success when the automatic sign-in fails", async () => {
    state.accept.mockResolvedValue(accepted);
    state.login.mockRejectedValue(new Error("403"));
    render(<AcceptInvitePage />);
    await submit();
    expect(await screen.findByText("You’re in!")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Your invitation has been accepted. You’ve joined Acme as member.",
      ),
    ).toBeInTheDocument();
  });

  it("keeps an existing account's password and asks to sign in", async () => {
    state.accept.mockResolvedValue({
      ...accepted,
      existing_account: true,
      password_set: false,
    });
    render(<AcceptInvitePage />);
    await submit();
    expect(await screen.findByText("Invitation accepted")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute(
      "href",
      "/login",
    );
    expect(state.login).not.toHaveBeenCalled();
  });

  it("validates the form and lists policy violations", async () => {
    state.accept.mockRejectedValue(
      apiError(422, "policy", {
        code: "password_policy_failed",
        violations: ["breached"],
      }),
    );
    render(<AcceptInvitePage />);
    await submit("short");
    expect(
      await screen.findAllByText("Password must be at least 8 characters"),
    ).not.toHaveLength(0);
    await userEvent.clear(screen.getByPlaceholderText("Min 8 characters"));
    await userEvent.clear(screen.getByPlaceholderText("Repeat password"));
    await submit("password123");
    expect(
      await screen.findByText("It is a commonly used password."),
    ).toBeInTheDocument();
  });

  it.each([
    [409, "Invitation has already been accepted", "Already accepted"],
    [410, "Invitation has been revoked", "Invitation revoked"],
    [410, "Invitation has expired", "Invitation expired"],
    [404, "Invitation not found", "Invalid invitation"],
  ])("maps %s %s", async (status, message, heading) => {
    state.accept.mockRejectedValue(apiError(status, message));
    render(<AcceptInvitePage />);
    await submit();
    expect(await screen.findByText(heading)).toBeInTheDocument();
  });

  it("shows a generic error with the request id", async () => {
    state.accept.mockRejectedValue(apiError(500, "boom"));
    render(<AcceptInvitePage />);
    await submit();
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
    expect(screen.getByText("Reference: req-7")).toBeInTheDocument();
  });

  it("shows the invalid state without a token", async () => {
    state.token = null;
    render(<AcceptInvitePage />);
    expect(await screen.findByText("Invalid invitation")).toBeInTheDocument();
  });
});
