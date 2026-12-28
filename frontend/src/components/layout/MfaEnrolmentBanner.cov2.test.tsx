import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ getMfaStatus: vi.fn() }));

vi.mock("@/lib/api/mfa", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/mfa")>()),
  getMfaStatus: mocks.getMfaStatus,
}));

import MfaEnrolmentBanner from "@/components/layout/MfaEnrolmentBanner";
import { renderWithProviders } from "@/test/render";

const due = {
  enabled: true,
  enrolled: false,
  organization_mfa_required: true,
  enrolment_due_at: "2030-05-17T12:00:00Z",
};

beforeEach(() => {
  mocks.getMfaStatus.mockReset();
});

describe("MfaEnrolmentBanner", () => {
  it("shows the reminder with the due date and a link to security settings", async () => {
    mocks.getMfaStatus.mockResolvedValue(due);
    renderWithProviders(<MfaEnrolmentBanner />);
    const banner = await screen.findByTestId("mfa-enrolment-banner");
    expect(banner).toHaveAttribute("role", "status");
    expect(banner).toHaveTextContent("Two-step verification required");
    expect(banner).toHaveTextContent(
      "before 2030-05-17T12:00:00.000Z to keep access",
    );
    expect(screen.getByRole("link", { name: "Set it up" })).toHaveAttribute(
      "href",
      "/settings?tab=security",
    );
  });

  it.each([
    ["MFA disabled", { ...due, enabled: false }],
    ["already enrolled", { ...due, enrolled: true }],
    [
      "organization does not require MFA",
      { ...due, organization_mfa_required: false },
    ],
    ["no due date", { ...due, enrolment_due_at: null }],
  ])("renders nothing when %s", async (_name, status) => {
    mocks.getMfaStatus.mockResolvedValue(status);
    const { container } = renderWithProviders(<MfaEnrolmentBanner />);
    await waitFor(() => expect(mocks.getMfaStatus).toHaveBeenCalled());
    await waitFor(() =>
      expect(
        screen.queryByTestId("mfa-enrolment-banner"),
      ).not.toBeInTheDocument(),
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("renders nothing while loading or when the status request fails", async () => {
    mocks.getMfaStatus.mockRejectedValue(new Error("nope"));
    const { container } = renderWithProviders(<MfaEnrolmentBanner />);
    await waitFor(() => expect(mocks.getMfaStatus).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
