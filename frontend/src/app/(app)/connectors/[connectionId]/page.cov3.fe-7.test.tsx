import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import ConnectorDetailRoutePage from "./page";

vi.mock("@/components/connectors/ConnectorConnectionDetailPage", () => ({
  ConnectorConnectionDetailPage: ({
    connectionId,
  }: {
    connectionId: string;
  }) => <p>connection {connectionId}</p>,
}));

describe("connector detail route", () => {
  it("passes the decoded connection id to the detail page", async () => {
    render(
      await ConnectorDetailRoutePage({
        params: Promise.resolve({ connectionId: "conn%3A42%20a" }),
      }),
    );

    expect(screen.getByText("connection conn:42 a")).toBeInTheDocument();
  });
});
