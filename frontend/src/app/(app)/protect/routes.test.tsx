import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import ContentPage from "./content/page";
import DetectorsRoute from "./detectors/page";
import FindingsRoute from "./findings/page";
import IssueRoute from "./issues/[issueId]/page";
import IssuesRoute from "./issues/page";
import ProtectLayout from "./layout";
import InsightsRoute from "./page";
import PoliciesRoute from "./policies/page";
import ScanPoliciesRoute from "./scan-policies/page";
import SettingsRoute from "./settings/page";

vi.mock("@/components/protect/AgentInsightsPage", () => ({
  AgentInsightsPage: () => "insights",
}));
vi.mock("@/components/protect/ContentInsightsPage", () => ({
  ContentInsightsPage: () => "content",
}));
vi.mock("@/components/protect/DetectorsPage", () => ({
  DetectorsPage: () => "detectors",
}));
vi.mock("@/components/protect/FindingsPage", () => ({
  FindingsPage: () => "findings",
}));
vi.mock("@/components/protect/IssuesPage", () => ({
  IssuesPage: ({ initialIssueId }: { initialIssueId?: string }) =>
    `issues ${initialIssueId ?? "all"}`,
}));
vi.mock("@/components/protect/PoliciesPage", () => ({
  PoliciesPage: () => "policies",
}));
vi.mock("@/components/protect/ProtectSettingsPage", () => ({
  ProtectSettingsPage: () => "settings",
}));
vi.mock("@/components/protect/ProtectShell", () => ({
  ProtectShell: ({ children }: { children: ReactNode }) => (
    <main>{children}</main>
  ),
}));
vi.mock("@/components/protect/ScanPoliciesPage", () => ({
  ScanPoliciesPage: () => "scan-policies",
}));

describe("protect routes", () => {
  it.each([
    [InsightsRoute, "insights"],
    [IssuesRoute, "issues all"],
    [PoliciesRoute, "policies"],
    [ContentPage, "content"],
    [FindingsRoute, "findings"],
    [ScanPoliciesRoute, "scan-policies"],
    [DetectorsRoute, "detectors"],
    [SettingsRoute, "settings"],
  ])("renders route %# in the shell", (Route, text) => {
    render(
      <ProtectLayout>
        <Route />
      </ProtectLayout>,
    );
    expect(screen.getByRole("main")).toHaveTextContent(text);
  });

  it("opens the issue of a notification link", async () => {
    render(
      await IssueRoute({ params: Promise.resolve({ issueId: "issue-7" }) }),
    );
    expect(screen.getByText("issues issue-7")).toBeInTheDocument();
  });
});
