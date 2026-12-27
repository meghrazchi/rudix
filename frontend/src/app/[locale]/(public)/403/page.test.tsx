import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import ForbiddenAliasPage from "./page";

describe("ForbiddenAliasPage", () => {
  it("renders the forbidden page alias with safe request id support", async () => {
    const page = await ForbiddenAliasPage({
      searchParams: Promise.resolve({
        rid: "req-403-alias",
      }),
    });

    render(page);

    expect(
      screen.getByRole("heading", { name: "You do not have access" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Trace ID:")).toBeInTheDocument();
    expect(screen.getByText("req-403-alias")).toBeInTheDocument();
  });
});
