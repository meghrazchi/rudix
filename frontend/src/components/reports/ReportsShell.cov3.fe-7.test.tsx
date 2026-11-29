import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ReportSectionPage } from "@/components/reports/ReportSectionPage";
import { ReportsShell } from "@/components/reports/ReportsShell";

const mocks = vi.hoisted(() => ({
  state: {} as {
    status: string;
    session: { role: string } | null;
  },
  pathname: "/reports",
  search: "",
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: mocks.state }),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => mocks.pathname,
  useSearchParams: () => new URLSearchParams(mocks.search),
}));

vi.mock("@/components/reports/ReportFilters", () => ({
  ReportFiltersProvider: ({ children }: { children: React.ReactNode }) =>
    children,
  GlobalReportFilters: () => <div>global filters</div>,
}));

vi.mock("@/components/reports/ReportsOverviewDashboard", () => ({
  ReportsOverviewDashboard: () => <p>workspace overview</p>,
}));

function signedIn(role: string) {
  mocks.state = { status: "authenticated", session: { role } };
}

function navLinks() {
  return within(
    screen.getByRole("navigation", { name: "Report sections" }),
  ).getAllByRole("link");
}

describe("ReportsShell", () => {
  beforeEach(() => {
    mocks.pathname = "/reports";
    mocks.search = "";
    signedIn("member");
  });

  it.each([
    { status: "loading", session: null },
    { status: "unauthenticated", session: null },
  ])("waits for a session while $status", (state) => {
    mocks.state = state;
    render(
      <ReportsShell>
        <p>report body</p>
      </ReportsShell>,
    );

    expect(screen.getByRole("status")).toHaveTextContent("Loading reports");
    expect(screen.queryByText("report body")).not.toBeInTheDocument();
  });

  it("shows only the member sections and marks the overview current", () => {
    render(
      <ReportsShell>
        <p>report body</p>
      </ReportsShell>,
    );

    expect(navLinks().map((link) => link.getAttribute("href"))).toEqual([
      "/reports",
      "/reports/usage-adoption",
      "/reports/feedback-issues",
    ]);
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByText("global filters")).toBeInTheDocument();
    expect(screen.getByText("report body")).toBeInTheDocument();
  });

  it("keeps the query string on links and marks the active section", () => {
    signedIn("owner");
    mocks.pathname = "/reports/knowledge-gaps";
    mocks.search = "date=7d";
    render(
      <ReportsShell>
        <p>report body</p>
      </ReportsShell>,
    );

    expect(navLinks()).toHaveLength(7);
    const active = screen.getByRole("link", { name: "Knowledge gaps" });
    expect(active).toHaveAttribute("aria-current", "page");
    expect(active).toHaveAttribute("href", "/reports/knowledge-gaps?date=7d");
    expect(screen.getByRole("link", { name: "Overview" })).not.toHaveAttribute(
      "aria-current",
    );
  });
});

describe("ReportSectionPage guards", () => {
  it("shows loading while the session resolves", () => {
    mocks.state = { status: "loading", session: null };
    render(<ReportSectionPage />);

    expect(screen.getByRole("status")).toHaveTextContent("Loading report");
  });

  it("reports an unknown section", () => {
    signedIn("owner");
    render(<ReportSectionPage slug="nope" />);

    expect(screen.getByText("Report not found")).toBeInTheDocument();
  });

  it.each([
    ["a member on an admin report", { role: "member" }],
    ["a missing session", null],
  ])("forbids %s", (_name, session) => {
    mocks.state = { status: "authenticated", session };
    render(<ReportSectionPage slug="permissions-access" />);

    expect(
      screen.getByRole("heading", { name: "Report unavailable" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Back to reports" }),
    ).toHaveAttribute("href", "/reports");
  });

  it.each(["member", "viewer", "reviewer"])(
    "gives a %s the personal overview",
    (role) => {
      signedIn(role);
      render(<ReportSectionPage />);

      expect(screen.getAllByRole("link", { name: "Open report" })).toHaveLength(
        3,
      );
      expect(screen.queryByText("workspace overview")).not.toBeInTheDocument();
    },
  );

  it("gives an admin the workspace overview", () => {
    signedIn("admin");
    render(<ReportSectionPage />);

    expect(screen.getByText("workspace overview")).toBeInTheDocument();
  });
});
