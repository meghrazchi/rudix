import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import StepUpDialog from "@/components/auth/StepUpDialog";
import { ApiClientError } from "@/lib/api/errors";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({ requestStepUp: vi.fn() }));

vi.mock("@/lib/api/mfa", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/mfa")>()),
  requestStepUp: (...args: unknown[]) => api.requestStepUp(...args),
}));

describe("StepUpDialog without a second factor", () => {
  it("asks the user to set up two-step verification", async () => {
    api.requestStepUp.mockRejectedValue(
      new ApiClientError({
        status: 403,
        code: "step_up_requires_mfa",
        message: "m",
        details: null,
        requestId: null,
        userMessage: "u",
        actionMessage: null,
        retryable: false,
      }),
    );
    const onDone = vi.fn();
    renderWithProviders(<StepUpDialog onDone={onDone} />);
    fireEvent.change(screen.getByLabelText("Authentication code"), {
      target: { value: "123456" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Set up two-step verification in your security settings to perform this action.",
    );
    expect(onDone).not.toHaveBeenCalled();
  });
});
