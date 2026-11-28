import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { InvoicesTable } from "@/components/settings/billing/InvoicesTable";
import { renderWithProviders } from "@/test/render";

describe("InvoicesTable", () => {
  it("links hosted invoices in a new tab without an opener and drops unsafe links", () => {
    renderWithProviders(
      <InvoicesTable
        invoices={[
          {
            id: "RUDIX-0001",
            date: "2026-01-01T00:00:00Z",
            amount_usd: 49,
            status: "paid",
            download_url: "https://invoice.stripe.com/i/acct/test",
          },
          {
            id: "RUDIX-0002",
            date: "2026-02-01T00:00:00Z",
            amount_usd: 49,
            status: "open",
            download_url: "javascript:alert(1)",
          },
        ]}
      />,
    );
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute(
      "href",
      "https://invoice.stripe.com/i/acct/test",
    );
    expect(links[0]).toHaveAttribute("target", "_blank");
    expect(links[0]).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getAllByText("$49.00")).toHaveLength(2);
  });
});
