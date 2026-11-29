import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import ReportPage from "./page";

vi.mock("@/components/reports/ReportSectionPage", () => ({
  ReportSectionPage: ({ slug }: { slug: string }) => (
    <p data-testid="report-section">{slug}</p>
  ),
}));

describe("report section route", () => {
  it("passes the awaited section param as the slug", async () => {
    render(
      await ReportPage({
        params: Promise.resolve({ section: "knowledge-gaps" }),
      }),
    );
    expect(screen.getByTestId("report-section")).toHaveTextContent(
      "knowledge-gaps",
    );
  });
});
