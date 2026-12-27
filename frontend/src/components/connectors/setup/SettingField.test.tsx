import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { SettingField } from "@/components/connectors/setup/SettingField";
import { renderWithProviders } from "@/test/render";

describe("SettingField", () => {
  it("uses the translated texts of a known source", () => {
    renderWithProviders(
      <SettingField
        providerKey="notion"
        name="include_comments"
        definition={{ type: "boolean", title: "From the schema" }}
        value={false}
        onChange={vi.fn()}
      />,
    );
    expect(screen.getByLabelText("Include page comments")).toBeInTheDocument();
  });

  it("names the problem of a number without limits", async () => {
    renderWithProviders(
      <SettingField
        providerKey="demo"
        name="count"
        definition={{ type: "integer" }}
        value="x"
        onChange={vi.fn()}
      />,
    );
    await userEvent.click(screen.getByLabelText("count"));
    await userEvent.tab();
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a number.");
  });
});
