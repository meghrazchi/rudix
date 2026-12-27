import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import ConnectorNewRoutePage from "@/app/(app)/connectors/new/[providerKey]/page";
import { ConnectorNewPage } from "@/components/connectors/ConnectorNewPage";

const mockSetupPage = vi.hoisted(() => ({
  render: vi.fn(),
}));

vi.mock("@/components/connectors/ConnectorSetupPage", () => ({
  ConnectorSetupPage: (props: {
    providerKey: string;
    connectionId?: string;
  }) => {
    const { providerKey } = props;
    mockSetupPage.render(props);
    return <div data-testid="connector-setup-page">{providerKey}</div>;
  },
}));

describe("ConnectorNewPage", () => {
  it("renders the shared setup page for Confluence", () => {
    render(<ConnectorNewPage providerKey="confluence" />);
    expect(screen.getByTestId("connector-setup-page")).toHaveTextContent(
      "confluence",
    );
    expect(mockSetupPage.render).toHaveBeenCalledWith({
      providerKey: "confluence",
    });
  });

  it.each([
    ["c1", "c1"],
    [["c1", "c2"], undefined],
  ])("passes one connection from the address: %s", async (connection, id) => {
    render(
      await ConnectorNewRoutePage({
        params: Promise.resolve({ providerKey: "amazon_s3" }),
        searchParams: Promise.resolve({ connection }),
      }),
    );
    expect(mockSetupPage.render).toHaveBeenLastCalledWith({
      providerKey: "amazon_s3",
      connectionId: id,
    });
  });
});
