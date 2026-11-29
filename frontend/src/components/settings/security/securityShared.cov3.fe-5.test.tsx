import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ShieldCheck } from "lucide-react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AuditEventPreview,
  formatAuthProvider,
  formatExpiryMs,
  formatTimestamp,
  fromList,
  isAdminLike,
  loginPolicySchema,
  SaveFeedback,
  SecurityPostureCard,
  ToggleSwitch,
  toList,
  trimToNull,
} from "@/components/settings/security/securityShared";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("securityShared formatters", () => {
  it("trims values and maps blank ones to null", () => {
    expect(trimToNull("  /audit ")).toBe("/audit");
    expect(trimToNull("   ")).toBeNull();
    expect(trimToNull(undefined)).toBeNull();
  });

  it("treats only owner and admin as admin-like", () => {
    expect(isAdminLike("owner")).toBe(true);
    expect(isAdminLike("admin")).toBe(true);
    expect(isAdminLike("member")).toBe(false);
    expect(isAdminLike(null)).toBe(false);
  });

  it("title-cases the auth provider and defaults to app", () => {
    expect(formatAuthProvider(undefined)).toBe("app");
    expect(formatAuthProvider("   ")).toBe("app");
    expect(formatAuthProvider(" azure_AD-sso ")).toBe("Azure Ad Sso");
  });

  it("formats timestamps with safe fallbacks", () => {
    expect(formatTimestamp(null)).toBe("Unknown");
    expect(formatTimestamp("")).toBe("Unknown");
    expect(formatTimestamp("2025-05-30T08:00:00Z")).toContain("2025");

    vi.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new RangeError("unsupported");
    });
    expect(formatTimestamp("2025-05-30T08:00:00Z")).toBe(
      "2025-05-30T08:00:00Z",
    );
  });

  it("describes the remaining session time", () => {
    const now = 1_700_000_000_000;
    vi.spyOn(Date, "now").mockReturnValue(now);

    expect(formatExpiryMs(null)).toBe("Unknown");
    expect(formatExpiryMs(now - 1)).toBe("Expired");
    expect(formatExpiryMs(now + 5 * 60_000)).toBe("5m remaining");
    expect(formatExpiryMs(now + 3 * 3_600_000)).toBe("3h remaining");
    expect(formatExpiryMs(now + 50 * 3_600_000)).toBe("2d remaining");
  });

  it("converts between lists and comma separated text", () => {
    expect(fromList(["a.com", "b.org"])).toBe("a.com, b.org");
    expect(toList(" a.com, ,b.org ,")).toEqual(["a.com", "b.org"]);
  });
});

describe("securityShared components", () => {
  it("renders save feedback only when there is a state", () => {
    const { container, rerender } = render(<SaveFeedback state={null} />);
    expect(container).toBeEmptyDOMElement();

    rerender(<SaveFeedback state={{ tone: "error", message: "Failed" }} />);
    expect(screen.getByText("Failed").className).toContain("text-rose-800");

    rerender(<SaveFeedback state={{ tone: "success", message: "Saved" }} />);
    expect(screen.getByText("Saved").className).toContain("text-emerald-800");
  });

  it("toggles to the opposite value and ignores clicks when disabled", async () => {
    const onChange = vi.fn();
    const { rerender } = render(<ToggleSwitch checked onChange={onChange} />);
    await userEvent.click(screen.getByRole("switch"));
    expect(onChange).toHaveBeenLastCalledWith(false);

    rerender(<ToggleSwitch checked={false} onChange={onChange} disabled />);
    expect(screen.getByRole("switch")).toBeDisabled();
    expect(screen.getByRole("switch")).toHaveAttribute("aria-checked", "false");
    await userEvent.click(screen.getByRole("switch"));
    expect(onChange).toHaveBeenCalledTimes(1);
  });

  it.each([
    [true, "On"],
    [false, "Off"],
    [null, "Not known"],
  ] as const)("labels a posture status of %s", (status, label) => {
    render(
      <SecurityPostureCard
        icon={ShieldCheck}
        label="Tenant isolation"
        status={status}
        detail="Detail"
        activeLabel="On"
        inactiveLabel="Off"
        unknownLabel="Not known"
      />,
    );
    expect(screen.getByText(label)).toBeInTheDocument();
  });

  it("attributes an audit event without an actor to the system", () => {
    render(
      <AuditEventPreview
        event={{
          id: "evt-1",
          event_type: "auth.login",
          actor_email: null,
          created_at: "",
          summary: "Policy updated",
        }}
      />,
    );
    expect(screen.getByText("Policy updated")).toBeInTheDocument();
    expect(screen.getByText(/System/)).toHaveTextContent("System · Unknown");
  });

  it("validates the grace period as at most two digits", () => {
    const base = {
      domainAllowlist: "  a.com ",
      sessionTimeoutHours: "24",
      ssoRequired: false,
      inviteOnly: false,
      mfaRequired: false,
    };
    expect(
      loginPolicySchema.parse({ ...base, mfaGraceDays: "14" }).domainAllowlist,
    ).toBe("a.com");
    expect(
      loginPolicySchema.safeParse({ ...base, mfaGraceDays: "100" }).success,
    ).toBe(false);
  });
});
