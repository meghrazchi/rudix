import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import ConnectorsRoutePage from "./page";

vi.mock("@/components/connectors/ConnectorsPage", () => ({
  ConnectorsPage: () => <p>connectors screen</p>,
}));

describe("connectors route", () => {
  it("renders the connectors screen", () => {
    render(<ConnectorsRoutePage />);
    expect(screen.getByText("connectors screen")).toBeInTheDocument();
  });
});
