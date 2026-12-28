import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LinkedPeople } from "@/components/connectors/detail/LinkedPeople";
import { renderWithProviders } from "@/test/render";

const request = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/request", () => ({ apiRequest: request }));

const report = (over: Record<string, unknown> = {}) => ({
  policy: "enforced",
  offers_links: true,
  people_linked: 2,
  ...over,
});

describe("LinkedPeople", () => {
  beforeEach(() => {
    request.mockReset();
  });

  it("shows how many linked and where members do it", async () => {
    request.mockResolvedValue(report());
    renderWithProviders(<LinkedPeople connectionId="conn 1" />);
    expect(
      await screen.findByText("2 members linked their accounts."),
    ).toBeVisible();
    expect(screen.getByText(/in their profile/)).toBeVisible();
    expect(request).toHaveBeenCalledWith("/connectors/conn%201/source-access", {
      query: { limit: 1 },
    });
  });

  it.each([
    ["the source offers no links", report({ offers_links: false })],
    ["permissions are not followed", report({ policy: "record_only" })],
    ["the counts cannot be read", new Error("offline")],
  ])("is absent when %s", async (_, answer) => {
    request.mockImplementation(async () => {
      if (answer instanceof Error) throw answer;
      return answer;
    });
    const { container } = renderWithProviders(
      <LinkedPeople connectionId="c1" />,
    );
    await waitFor(() => expect(request).toHaveBeenCalled());
    await Promise.resolve();
    expect(container).toBeEmptyDOMElement();
  });
});
