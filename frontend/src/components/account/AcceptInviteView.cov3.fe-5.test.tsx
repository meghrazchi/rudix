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

describe("AcceptInviteView token loss", () => {
  it("treats a token that disappeared before submit as invalid", async () => {
    render(<AcceptInviteView />);
    await userEvent.type(
      await screen.findByPlaceholderText("Min 8 characters"),
      "password123",
    );
    await userEvent.type(
      screen.getByPlaceholderText("Repeat password"),
      "password123",
    );

    // The URL loses the token; toggling visibility re-renders the form.
    state.token = null;
    await userEvent.click(
      screen.getByRole("button", { name: "Show password" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Accept & set password" }),
    );

    expect(await screen.findByText("Invalid invitation")).toBeInTheDocument();
    expect(state.accept).not.toHaveBeenCalled();
  });
});
