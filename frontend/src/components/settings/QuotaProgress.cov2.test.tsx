import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { QuotaProgress } from "@/components/settings/QuotaProgress";

function bar() {
  return screen.getByRole("progressbar");
}

describe("QuotaProgress", () => {
  it("renders a normal state with description and no alert", () => {
    render(
      <QuotaProgress
        label="Seats"
        description="Team seats"
        used={5}
        total={10}
      />,
    );
    expect(screen.getByText("Team seats")).toBeInTheDocument();
    expect(bar()).toHaveAttribute("aria-valuenow", "50");
    expect(bar()).toHaveAttribute("aria-label", "Seats: 50%");
    expect(screen.getByText("5 / 10")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows a warning between warnAt and criticalAt", () => {
    render(<QuotaProgress label="Seats" used={85} total={100} />);
    expect(bar()).toHaveAttribute("aria-label", "Seats: 85% — warning");
    expect(screen.getByRole("alert")).toHaveTextContent(
      "85% used — approaching limit.",
    );
    expect(screen.getByRole("alert")).toHaveClass("text-amber-600");
  });

  it("shows critical at or above criticalAt", () => {
    render(<QuotaProgress label="Seats" used={95} total={100} />);
    expect(bar()).toHaveAttribute("aria-label", "Seats: 95% — critical");
    expect(screen.getByRole("alert")).toHaveTextContent(
      "95% used — quota almost exhausted.",
    );
    expect(screen.getByRole("alert")).toHaveClass("text-orange-600");
  });

  it("caps at 100 percent and reports the quota as reached", () => {
    render(<QuotaProgress label="Seats" used={150} total={100} />);
    expect(bar()).toHaveAttribute("aria-valuenow", "100");
    expect(bar()).toHaveAttribute("aria-label", "Seats: Quota reached");
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Quota reached — upgrade or reduce usage.",
    );
    expect(screen.getByRole("alert")).toHaveClass("text-rose-600");
  });

  it("honours custom thresholds", () => {
    render(
      <QuotaProgress
        label="Tokens"
        used={30}
        total={100}
        warnAt={20}
        criticalAt={40}
      />,
    );
    expect(bar()).toHaveAttribute("aria-label", "Tokens: 30% — warning");
  });

  it("renders an unlimited quota without a fill bar or alert", () => {
    const { container } = render(
      <QuotaProgress label="Calls" used={2500} total={null} unit="req" />,
    );
    expect(screen.getByText(/2\.5K req \/ Unlimited/)).toBeInTheDocument();
    expect(bar()).toHaveAttribute("aria-valuenow", "0");
    expect(container.querySelector("[style]")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("renders unlimited without a unit", () => {
    render(<QuotaProgress label="Calls" used={3} total={null} />);
    expect(screen.getByText("3 / Unlimited")).toBeInTheDocument();
  });

  it("does not repeat a storage unit for an unlimited quota", () => {
    render(<QuotaProgress label="Storage" used={1} total={null} unit="GB" />);
    expect(screen.getByText("1.0 GB / Unlimited")).toBeInTheDocument();
  });

  it("appends a non-storage unit once after a finite total", () => {
    render(<QuotaProgress label="Calls" used={2500} total={5000} unit="req" />);
    expect(screen.getByText("2.5K / 5.0K req")).toBeInTheDocument();
  });

  // Regression: GB/TB values carry their unit from formatValue; the unit used
  // to be appended again, so the total read "4.0 GB GB".
  it("does not repeat the unit after a storage total", () => {
    render(<QuotaProgress label="Storage" used={1} total={4} unit="GB" />);
    expect(screen.getByText("1.0 GB / 4.0 GB")).toBeInTheDocument();
  });

  it("treats a zero total as zero percent", () => {
    render(<QuotaProgress label="Zero" used={5} total={0} />);
    expect(bar()).toHaveAttribute("aria-valuenow", "0");
  });

  it("formats large numbers and storage units", () => {
    render(
      <QuotaProgress label="Tokens" used={2_500_000_000} total={5_000_000} />,
    );
    expect(screen.getByText("2.5B / 5.0M")).toBeInTheDocument();
  });

  it("formats GB values and switches to TB above 1000", () => {
    render(
      <QuotaProgress label="Storage" used={12.34} total={2000} unit="GB" />,
    );
    expect(screen.getByText("12.3 GB / 2.0 TB")).toBeInTheDocument();
  });
});
