import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  SourceCountChips,
  UsageCredentialBreakdown,
} from "@/components/admin/usage/CredentialBreakdown";

const row = (key: string) => ({
  key,
  event_count: 3,
  input_tokens: 10,
  output_tokens: 5,
  estimated_cost_usd: 0.5,
});

describe("UsageCredentialBreakdown", () => {
  it("renders provider and source tables with labels", () => {
    render(
      <UsageCredentialBreakdown
        providers={[row("openai")]}
        sources={[row("mixed"), row("custom")]}
      />,
    );
    expect(screen.getByText("By provider")).toBeVisible();
    expect(screen.getByText("openai")).toBeVisible();
    expect(screen.getByText("Mixed")).toBeVisible();
    expect(screen.getByText("custom")).toBeVisible();
  });

  it("omits an empty table and renders nothing when both are empty", () => {
    const { container, rerender } = render(
      <UsageCredentialBreakdown providers={[]} sources={[row("platform")]} />,
    );
    expect(screen.queryByText("By provider")).not.toBeInTheDocument();
    expect(screen.getByText("Platform key")).toBeVisible();
    rerender(
      <UsageCredentialBreakdown providers={[row("openai")]} sources={[]} />,
    );
    expect(screen.queryByText("By key source")).not.toBeInTheDocument();
    rerender(<UsageCredentialBreakdown providers={[]} sources={[]} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("SourceCountChips", () => {
  it("shows counts sorted by size", () => {
    render(<SourceCountChips breakdown={{ platform: 1, organization: 7 }} />);
    const chips = screen.getAllByText(/: \d/);
    expect(chips[0]).toHaveTextContent("Organization key: 7");
  });

  it("renders nothing without data", () => {
    const { container, rerender } = render(
      <SourceCountChips breakdown={undefined} />,
    );
    expect(container).toBeEmptyDOMElement();
    rerender(<SourceCountChips breakdown={{}} />);
    expect(container).toBeEmptyDOMElement();
  });
});
