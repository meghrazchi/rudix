import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  SourceCountChips,
  UsageCredentialBreakdown,
} from "@/components/admin/usage/CredentialBreakdown";
import { renderWithProviders } from "@/test/render";

const item = (key: string) => ({
  key,
  event_count: 3,
  input_tokens: 1000,
  output_tokens: 200,
  estimated_cost_usd: 1.5,
});

describe("UsageCredentialBreakdown", () => {
  it("shows providers and key sources with their amounts", () => {
    renderWithProviders(
      <UsageCredentialBreakdown
        providers={[item("openai")]}
        sources={[item("mixed"), item("custom")]}
      />,
    );
    const row = within(
      screen.getByRole("table", { name: "By provider" }),
    ).getByRole("row", { name: /openai/ });
    expect(row).toHaveTextContent("openai31,200$1.50");
    expect(screen.getByText("Mixed")).toBeVisible();
    expect(screen.getByText("custom")).toBeVisible();
  });

  it("omits an empty table and renders nothing when both are empty", () => {
    renderWithProviders(
      <UsageCredentialBreakdown providers={[]} sources={[item("platform")]} />,
    );
    expect(screen.queryByText("By provider")).not.toBeInTheDocument();
    expect(screen.getByText("Platform key")).toBeVisible();
  });

  it("omits the source table, and the whole part without data", () => {
    const { rerender } = renderWithProviders(
      <UsageCredentialBreakdown providers={[item("openai")]} sources={[]} />,
    );
    expect(screen.queryByText("By key source")).not.toBeInTheDocument();
    rerender(<UsageCredentialBreakdown providers={[]} sources={[]} />);
    expect(screen.queryByRole("table")).toBeNull();
  });
});

describe("SourceCountChips", () => {
  it("shows counts, largest first", () => {
    renderWithProviders(
      <SourceCountChips breakdown={{ platform: 2, organization: 7 }} />,
    );
    expect(screen.getAllByRole("term").map((term) => term.textContent)).toEqual(
      ["Organization key", "Platform key"],
    );
    expect(screen.getAllByRole("definition")[0]).toHaveTextContent("7");
  });

  it("renders nothing without data", () => {
    const { rerender } = renderWithProviders(
      <SourceCountChips breakdown={undefined} />,
    );
    expect(screen.queryByText("By key source")).toBeNull();
    rerender(<SourceCountChips breakdown={{}} />);
    expect(screen.queryByText("By key source")).toBeNull();
  });
});
