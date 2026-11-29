import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  applyDisplayLanguage,
  changePasswordSchema,
  ConfirmDialog,
  deriveDisplayName,
  getInitials,
} from "@/components/user/profile/profileShared";

afterEach(() => {
  document.documentElement.lang = "";
  document.documentElement.dir = "";
});

describe("getInitials", () => {
  it("returns a question mark without any source", () => {
    expect(getInitials(null, null)).toBe("?");
    expect(getInitials("", null)).toBe("?");
  });

  it("returns a question mark when the source has only separators", () => {
    expect(getInitials("._-", null)).toBe("?");
  });

  it("uses the first two letters of a single part", () => {
    expect(getInitials("alice", null)).toBe("AL");
  });

  it("uses the first letters of two parts and ignores extra parts", () => {
    expect(getInitials("alex jones smith", null)).toBe("AJ");
    expect(getInitials(null, "sam.lee@example.com")).toBe("SL");
  });

  it("prefers the name over the email", () => {
    expect(getInitials("Zed", "alex@example.com")).toBe("ZE");
  });
});

describe("deriveDisplayName", () => {
  it("returns an empty string without an email", () => {
    expect(deriveDisplayName(null)).toBe("");
    expect(deriveDisplayName("")).toBe("");
  });

  it("capitalises the parts of the local name", () => {
    expect(deriveDisplayName("alex.jones-smith_x@example.com")).toBe(
      "Alex Jones Smith X",
    );
  });
});

describe("applyDisplayLanguage", () => {
  it("sets the cookie, lang and direction for the locale", () => {
    applyDisplayLanguage("fa");
    expect(document.cookie).toContain("=fa");
    expect(document.documentElement.dir).toBe("rtl");
    expect(document.documentElement.lang).toMatch(/^fa/);
    applyDisplayLanguage("en");
    expect(document.documentElement.dir).toBe("ltr");
    expect(document.documentElement.lang).toBe("en-US");
  });
});

describe("changePasswordSchema", () => {
  const valid = {
    currentPassword: "old",
    newPassword: "longenough1",
    confirmNewPassword: "longenough1",
  };

  it("accepts a valid change", () => {
    expect(changePasswordSchema.safeParse(valid).success).toBe(true);
  });

  it.each([
    [{ currentPassword: "" }, "Current password is required."],
    [
      { newPassword: "short", confirmNewPassword: "short" },
      "New password must be at least 8 characters.",
    ],
    [
      { newPassword: "x".repeat(129), confirmNewPassword: "x".repeat(129) },
      "New password must not exceed 128 characters.",
    ],
    [{ confirmNewPassword: "" }, "Please confirm your new password."],
    [{ confirmNewPassword: "different1" }, "Passwords do not match."],
  ])("rejects %j", (patch, message) => {
    const result = changePasswordSchema.safeParse({ ...valid, ...patch });
    expect(result.success).toBe(false);
    if (!result.success) {
      expect(result.error.issues.map((i) => i.message)).toContain(message);
    }
  });
});

describe("ConfirmDialog", () => {
  it("renders content and wires confirm and cancel", () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    render(
      <ConfirmDialog
        title="Sure?"
        body="Really."
        confirmLabel="Do it"
        onConfirm={onConfirm}
        onCancel={onCancel}
        isPending={false}
      >
        <p>extra child</p>
      </ConfirmDialog>,
    );
    expect(screen.getByRole("dialog", { name: "Sure?" })).toBeInTheDocument();
    expect(screen.getByText("extra child")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Do it" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Do it" }).className).toContain(
      "bg-[#3525cd]",
    );
  });

  it("styles the danger variant and disables actions while pending", () => {
    render(
      <ConfirmDialog
        title="Delete"
        body="b"
        confirmLabel="Go"
        onConfirm={vi.fn()}
        onCancel={vi.fn()}
        isPending
        danger
      />,
    );
    const pending = screen.getByRole("button", { name: "Please wait…" });
    expect(pending).toBeDisabled();
    expect(pending.className).toContain("border-rose-300");
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();
  });
});
