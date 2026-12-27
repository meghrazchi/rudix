import { screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { AppNotFoundPage } from "@/components/layout/AppNotFoundPage";
import { renderWithProviders } from "@/test/render";

it("says that the page is unknown and leads back to the chat", () => {
  renderWithProviders(<AppNotFoundPage />);
  expect(
    screen.getByRole("heading", { level: 1, name: "Page not found" }),
  ).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Back to chat" })).toHaveAttribute(
    "href",
    "/chat",
  );
});
