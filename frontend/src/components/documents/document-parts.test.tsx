import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { MenuItem } from "@/components/documents/MenuItem";
import { RelativeDate } from "@/components/documents/RelativeDate";
import { StatusText } from "@/components/documents/StatusText";
import { renderWithProviders } from "@/test/render";

describe("RelativeDate", () => {
  it("shows the distance with the full date on hover", () => {
    const value = new Date(Date.now() - 2 * 86_400_000).toISOString();
    renderWithProviders(<RelativeDate value={value} />);
    const time = screen.getByText("2 days ago");
    expect(time).toHaveAttribute("datetime", value);
    expect(time.title).not.toBe("");
  });

  it("shows a value that is not a date as it is", () => {
    renderWithProviders(<RelativeDate value="soon" />);
    expect(screen.getByText("soon")).toBeInTheDocument();
  });
});

describe("StatusText", () => {
  it("adds a dot to problems only", () => {
    renderWithProviders(
      <>
        <StatusText label="Ready" />
        <StatusText label="Late" tone="warning" />
        <StatusText label="Broken" tone="danger" />
      </>,
    );
    expect(screen.getByText("Ready").children).toHaveLength(0);
    expect(screen.getByText("Late").firstElementChild).toHaveClass(
      "bg-app-warning",
    );
    expect(screen.getByText("Broken").firstElementChild).toHaveClass(
      "bg-app-danger",
    );
  });
});

describe("MenuItem", () => {
  it("runs an action or follows a link", () => {
    const onClick = vi.fn();
    renderWithProviders(
      <>
        <MenuItem icon={null} label="Run" onClick={onClick} />
        <MenuItem icon={null} label="Open" href="/x" />
        <MenuItem icon={null} label="Off" disabled danger />
      </>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("link", { name: "Open" })).toHaveAttribute(
      "href",
      "/x",
    );
    expect(screen.getByRole("button", { name: "Off" })).toBeDisabled();
  });
});
