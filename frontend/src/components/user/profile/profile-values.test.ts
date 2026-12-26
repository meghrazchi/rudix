import { describe, expect, it } from "vitest";

import {
  deriveDisplayName,
  getInitials,
  timeZoneLabel,
} from "@/components/user/profile/profile-values";

describe("profile values", () => {
  it("builds initials from one or two parts", () => {
    expect(getInitials("")).toBe("?");
    expect(getInitials("._-")).toBe("?");
    expect(getInitials("alice")).toBe("AL");
    expect(getInitials("alex jones smith")).toBe("AJ");
  });

  it("derives a name from the email", () => {
    expect(deriveDisplayName("")).toBe("");
    expect(deriveDisplayName("alex.jones-smith_x@example.com")).toBe(
      "Alex Jones Smith X",
    );
  });

  it("names a time zone by city and offset", () => {
    expect(timeZoneLabel("Asia/Kolkata")).toBe("Kolkata (GMT+5:30)");
    expect(timeZoneLabel("America/Los_Angeles")).toMatch(
      /^Los Angeles \(GMT-[78]\)$/,
    );
  });
});
