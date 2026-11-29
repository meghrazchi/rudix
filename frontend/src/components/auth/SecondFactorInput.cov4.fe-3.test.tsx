import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { SecondFactorInput } from "@/components/auth/SecondFactorInput";
import { renderWithProviders } from "@/test/render";

describe("SecondFactorInput without recovery", () => {
  it("offers no recovery-code toggle", () => {
    renderWithProviders(
      <SecondFactorInput
        id="factor"
        mode="totp"
        value=""
        onChange={vi.fn()}
        onModeChange={vi.fn()}
        allowRecovery={false}
      />,
    );

    expect(screen.getByLabelText("Authentication code")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
