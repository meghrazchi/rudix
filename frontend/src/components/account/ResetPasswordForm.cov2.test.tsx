import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ resetPassword: vi.fn() }));

vi.mock("@/lib/api/auth-account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/auth-account")>()),
  ...api,
}));

import { ResetPasswordForm } from "@/components/account/ResetPasswordForm";

beforeEach(() => {
  api.resetPassword.mockReset();
  window.history.replaceState(null, "", "/en/reset-password#token=tok-1");
});

afterEach(() => {
  window.history.replaceState(null, "", "/");
});

describe("ResetPasswordForm password visibility", () => {
  it("toggles both password fields between hidden and visible", async () => {
    render(<ResetPasswordForm />);
    const password = await screen.findByLabelText("New password");
    const confirm = screen.getByLabelText("Confirm new password");
    expect(password).toHaveAttribute("type", "password");
    expect(confirm).toHaveAttribute("type", "password");

    await userEvent.click(
      screen.getByRole("button", { name: "Show password" }),
    );
    expect(password).toHaveAttribute("type", "text");
    expect(confirm).toHaveAttribute("type", "text");

    await userEvent.click(
      screen.getByRole("button", { name: "Hide password" }),
    );
    expect(password).toHaveAttribute("type", "password");
    expect(confirm).toHaveAttribute("type", "password");
  });

  it("submits the token from the fragment with the new password", async () => {
    api.resetPassword.mockResolvedValue({ reset: true });
    render(<ResetPasswordForm />);
    await userEvent.type(
      await screen.findByLabelText("New password"),
      "brand-new-pass",
    );
    await userEvent.type(
      screen.getByLabelText("Confirm new password"),
      "brand-new-pass",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Set new password" }),
    );
    expect(await screen.findByText("Password changed")).toBeInTheDocument();
    expect(api.resetPassword).toHaveBeenCalledWith("tok-1", "brand-new-pass");
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute(
      "href",
      "/login",
    );
  });
});
