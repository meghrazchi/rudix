import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  KpiCard,
  RecommendedActionCard,
  ReportHeader,
} from "@/components/reports/report-ui";

describe("report UI optional props", () => {
  it("renders header eyebrow and actions, and a KPI change", () => {
    render(
      <>
        <ReportHeader
          title="Title"
          description="Description"
          eyebrow="Custom eyebrow"
          actions={<button type="button">Export</button>}
        />
        <KpiCard label="Questions" value="12" change="+4%" />
      </>,
    );

    expect(screen.getByText("Custom eyebrow")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export" })).toBeInTheDocument();
    expect(screen.getByText("+4%")).toHaveClass("text-emerald-700");
  });

  it("shows impact alone, or priority with the default suffix", () => {
    render(
      <>
        <RecommendedActionCard
          title="Impact only"
          description="First"
          impact="Better coverage"
        />
        <RecommendedActionCard
          title="Priority only"
          description="Second"
          priority="High"
        />
      </>,
    );

    expect(screen.getByText("Better coverage")).toBeInTheDocument();
    expect(screen.getByText("High priority")).toBeInTheDocument();
  });
});
