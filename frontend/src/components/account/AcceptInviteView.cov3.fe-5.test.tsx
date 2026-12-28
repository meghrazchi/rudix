import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AcceptInviteView } from "@/components/account/AcceptInviteView";

const state = vi.hoisted(() => ({
  token: "invite-token" as string | null,
  accept: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useSearchParams: () => ({
    get: (key: string) => (key === "token" ? state.token : null),
  }),
}));
vi.mock("@/lib/api/team-invitations", () => ({
  acceptInvitation: state.accept,
}));

describe("AcceptInviteView token", () => {
  it("treats a token that disappeared before submit as invalid", async () => {
    const view = render(<AcceptInviteView key="a" />);
    await userEvent.type(
      await screen.findByPlaceholderText("Min 8 characters"),
      "password123",
    );
    await userEvent.type(
      screen.getByPlaceholderText("Repeat password"),
      "password123",
    );

    // The URL loses the token.
    state.token = null;
    view.rerender(<AcceptInviteView key="b" />);

    expect(await screen.findByText("Invalid invitation")).toBeInTheDocument();
    expect(state.accept).not.toHaveBeenCalled();
  });

  it("takes the token from the fragment and removes it from the address", async () => {
    state.token = null;
    state.accept.mockRejectedValue(new Error("offline"));
    window.history.replaceState(null, "", "/en/accept-invite#token=hash-token");
    render(<AcceptInviteView />);
    await userEvent.type(
      await screen.findByPlaceholderText("Min 8 characters"),
      "password123",
    );
    expect(window.location.hash).toBe("");
    await userEvent.type(
      screen.getByPlaceholderText("Repeat password"),
      "password123",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Accept & set password" }),
    );
    expect(state.accept).toHaveBeenCalledWith("hash-token", "password123");
  });
});
