import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  ReportBackendDataProvider,
  useReportBackendData,
} from "@/components/reports/ReportBackendData";

const mocks = vi.hoisted(() => ({
  getReportsOverview: vi.fn(),
  filters: { date: "7d" },
}));

vi.mock("@/lib/reports-overview", () => ({
  getReportsOverview: mocks.getReportsOverview,
}));

vi.mock("@/components/reports/ReportFilters", () => ({
  useReportFilters: () => ({ filters: mocks.filters }),
}));

function Consumer() {
  const data = useReportBackendData();
  return <p>conflicts: {data.conflicts?.total ?? "none"}</p>;
}

function renderProvider() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ReportBackendDataProvider>
        <Consumer />
      </ReportBackendDataProvider>
    </QueryClientProvider>,
  );
}

describe("ReportBackendDataProvider", () => {
  beforeEach(() => {
    mocks.getReportsOverview.mockReset();
    mocks.getReportsOverview.mockResolvedValue({
      conflicts: { total: 3 },
      unavailable: [],
    });
  });

  it("shows loading, then hands the filtered data to consumers", async () => {
    renderProvider();
    expect(screen.getByRole("status")).toHaveTextContent("Loading report data");

    expect(await screen.findByText("conflicts: 3")).toBeInTheDocument();
    expect(mocks.getReportsOverview).toHaveBeenCalledWith(mocks.filters);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("names the sources that could not be loaded", async () => {
    mocks.getReportsOverview.mockResolvedValue({
      conflicts: null,
      unavailable: ["trust", "connectors"],
    });
    renderProvider();

    expect(await screen.findByText("conflicts: none")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "trust, connectors could not be loaded for your current role or filter scope.",
    );
  });

  it("retries after an error", async () => {
    mocks.getReportsOverview.mockRejectedValueOnce(new Error("down"));
    renderProvider();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Report data unavailable",
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("conflicts: 3")).toBeInTheDocument();
    expect(mocks.getReportsOverview).toHaveBeenCalledTimes(2);
  });

  it("rejects use outside the provider", () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(() => render(<Consumer />)).toThrow(
      "useReportBackendData must be used inside ReportBackendDataProvider",
    );
    error.mockRestore();
  });
});
