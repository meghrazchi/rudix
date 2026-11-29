import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { buildLocalizedPublicMetadata } from "@/lib/public-site/seo";

const getPublicStatusSnapshot = vi.fn();
const setRequestLocale = vi.fn();

vi.mock("next-intl/server", () => ({
  setRequestLocale: (locale: string) => setRequestLocale(locale),
}));
vi.mock("@/lib/api/public-status", () => ({
  getPublicStatusSnapshot: () => getPublicStatusSnapshot(),
}));
vi.mock("@/components/public/PublicMarketingLayout", () => ({
  PublicMarketingLayout: ({
    children,
    pageLabel,
  }: {
    children: React.ReactNode;
    pageLabel: string;
  }) => (
    <div data-testid="layout" data-label={pageLabel}>
      {children}
    </div>
  ),
}));
vi.mock("@/components/public/pages/StatusPage", () => ({
  StatusPage: ({
    snapshot,
    loadError,
  }: {
    snapshot: unknown;
    loadError: string | null;
  }) => (
    <div
      data-testid="status"
      data-snapshot={JSON.stringify(snapshot)}
      data-error={loadError ?? ""}
    />
  ),
}));
vi.mock("@/components/public/pages/LandingPage", () => ({
  LandingPage: () => <div data-testid="landing" />,
}));
vi.mock("@/components/public/pages/legal/SubprocessorsPage", () => ({
  SubprocessorsPage: () => <div data-testid="subprocessors" />,
}));
vi.mock("@/components/chat/SharedAnswerPage", () => ({
  SharedAnswerPage: ({ token }: { token: string }) => (
    <div data-testid="shared-answer">{token}</div>
  ),
}));
vi.mock("@/components/graph/GraphEntityDetailPage", () => ({
  GraphEntityDetailPage: ({ entityId }: { entityId: string }) => (
    <div data-testid="graph-entity">{entityId}</div>
  ),
}));
vi.mock("@/components/reports/ReportsShell", () => ({
  ReportsShell: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="reports-shell">{children}</div>
  ),
}));
vi.mock("@/components/reports/ReportSectionPage", () => ({
  ReportSectionPage: () => <div data-testid="report-section" />,
}));
vi.mock("@/components/admin/AdminAgentPolicyPage", () => ({
  AdminAgentPolicyPage: () => <div data-testid="agent-policy" />,
}));
vi.mock("@/components/admin/AdminDeletionStatusPage", () => ({
  AdminDeletionStatusPage: () => <div data-testid="deletion" />,
}));
vi.mock("@/components/admin/AdminGovernancePage", () => ({
  AdminGovernancePage: () => <div data-testid="governance" />,
}));
vi.mock("@/components/admin/AdminObservabilityPage", () => ({
  AdminObservabilityPage: () => <div data-testid="observability" />,
}));
vi.mock("@/components/admin/AdminQuotasPage", () => ({
  AdminQuotasPage: () => <div data-testid="quotas" />,
}));
vi.mock("@/components/admin/AdminSourceHealthPage", () => ({
  AdminSourceHealthPage: () => <div data-testid="source-health" />,
}));
vi.mock("@/components/admin/AdminTroubleshootingBundlePage", () => ({
  AdminTroubleshootingBundlePage: () => <div data-testid="bundle" />,
}));
vi.mock("@/components/chat/ChatPage", () => ({
  ChatPage: () => <div data-testid="chat" />,
}));
vi.mock("@/components/evaluations/ab-test-panel", () => ({
  AbTestPanel: () => <div data-testid="ab-panel" />,
}));
vi.mock("@/components/workspace/AgentWorkspacePage", () => ({
  AgentWorkspacePage: () => <div data-testid="agent-workspace" />,
}));

import SharedAnswerRoutePage from "./(app)/chat/answer-shared/[token]/page";
import GraphEntityRoutePage from "./(app)/graph/entities/[entityId]/page";
import ReportsLayout from "./(app)/reports/layout";
import ReportsOverviewPage from "./(app)/reports/page";
import AdminAgentPolicyRoutePage from "./(app)/admin/agent-policy/page";
import AdminDocumentDeletionRoutePage from "./(app)/admin/documents/deletion/page";
import AdminGovernanceRoutePage from "./(app)/admin/governance/page";
import AdminObservabilityRoutePage from "./(app)/admin/observability/page";
import AdminQuotasRoutePage from "./(app)/admin/quotas/page";
import AdminSourceHealthRoutePage from "./(app)/admin/source-health/page";
import TroubleshootingBundleRoutePage from "./(app)/admin/troubleshooting-bundle/page";
import ChatRoutePage from "./(app)/chat/page";
import AbTestsPage from "./(app)/evaluations/ab-tests/page";
import AgentWorkspaceRoutePage from "./(app)/workspace/agent/page";
import Home, {
  generateMetadata as homeMetadata,
} from "./[locale]/(public)/page";
import SubprocessorsRoute, {
  generateMetadata as subprocessorsMetadata,
} from "./[locale]/(public)/legal/subprocessors/page";
import StatusRoute, {
  generateMetadata as statusMetadata,
} from "./[locale]/(public)/status/page";

beforeEach(() => {
  getPublicStatusSnapshot.mockReset();
  setRequestLocale.mockReset();
});

describe("app route pages", () => {
  it("passes the share token to the shared answer page", async () => {
    render(
      await SharedAnswerRoutePage({
        params: Promise.resolve({ token: "tok-1" }),
      }),
    );
    expect(screen.getByTestId("shared-answer")).toHaveTextContent("tok-1");
  });

  it("passes the entity id to the graph entity page", async () => {
    render(
      await GraphEntityRoutePage({
        params: Promise.resolve({ entityId: "ent-9" }),
      }),
    );
    expect(screen.getByTestId("graph-entity")).toHaveTextContent("ent-9");
  });

  it("wraps reports children in the shell", () => {
    render(
      <ReportsLayout>
        <span data-testid="child" />
      </ReportsLayout>,
    );
    expect(screen.getByTestId("reports-shell")).toContainElement(
      screen.getByTestId("child"),
    );
  });

  it.each([
    ["reports overview", ReportsOverviewPage, "report-section"],
    ["agent policy", AdminAgentPolicyRoutePage, "agent-policy"],
    ["deletion", AdminDocumentDeletionRoutePage, "deletion"],
    ["governance", AdminGovernanceRoutePage, "governance"],
    ["observability", AdminObservabilityRoutePage, "observability"],
    ["quotas", AdminQuotasRoutePage, "quotas"],
    ["source health", AdminSourceHealthRoutePage, "source-health"],
    ["troubleshooting bundle", TroubleshootingBundleRoutePage, "bundle"],
    ["chat", ChatRoutePage, "chat"],
    ["agent workspace", AgentWorkspaceRoutePage, "agent-workspace"],
  ])("renders the %s route", (_name, Page, testId) => {
    render(<Page />);
    expect(screen.getByTestId(testId)).toBeInTheDocument();
  });

  it("renders the A/B tests route with its heading", () => {
    render(<AbTestsPage />);
    expect(
      screen.getByRole("heading", { name: "A/B Testing" }),
    ).toBeInTheDocument();
    expect(screen.getByTestId("ab-panel")).toBeInTheDocument();
  });
});

describe("public route pages", () => {
  it("builds localized metadata for the landing page", async () => {
    const meta = await homeMetadata({
      params: Promise.resolve({ locale: "de" }),
    });
    expect(meta).toEqual(
      buildLocalizedPublicMetadata({ locale: "de", seoKey: "home", path: "/" }),
    );
  });

  it("builds localized metadata for subprocessors", async () => {
    const meta = await subprocessorsMetadata({
      params: Promise.resolve({ locale: "en" }),
    });
    expect(meta).toEqual(
      buildLocalizedPublicMetadata({
        locale: "en",
        seoKey: "subprocessors",
        path: "/legal/subprocessors",
      }),
    );
  });

  it("builds localized metadata for status", async () => {
    const meta = await statusMetadata({
      params: Promise.resolve({ locale: "en" }),
    });
    expect(meta).toEqual(
      buildLocalizedPublicMetadata({
        locale: "en",
        seoKey: "status",
        path: "/status",
      }),
    );
  });

  it("sets the request locale from route params", async () => {
    const value = { locale: "fr" };
    const params = Object.assign(Promise.resolve(value), {
      status: "fulfilled",
      value,
    });
    render(<Home params={params} />);
    expect(await screen.findByTestId("landing")).toBeInTheDocument();
    expect(setRequestLocale).toHaveBeenCalledWith("fr");
    expect(screen.getByTestId("layout")).toHaveAttribute(
      "data-label",
      "Rudix public landing page",
    );
    expect(screen.getByTestId("landing")).toBeInTheDocument();
  });

  it("renders subprocessors inside the marketing layout", () => {
    render(<SubprocessorsRoute />);
    expect(screen.getByTestId("subprocessors")).toBeInTheDocument();
  });

  it("renders the status page with the live snapshot", async () => {
    getPublicStatusSnapshot.mockResolvedValue({ overall: "operational" });
    render(await StatusRoute({ params: Promise.resolve({ locale: "es" }) }));
    expect(setRequestLocale).toHaveBeenCalledWith("es");
    const node = screen.getByTestId("status");
    expect(node).toHaveAttribute(
      "data-snapshot",
      JSON.stringify({ overall: "operational" }),
    );
    expect(node).toHaveAttribute("data-error", "");
  });

  it("renders a safe load error when the snapshot fails", async () => {
    getPublicStatusSnapshot.mockRejectedValue(new Error("boom secret"));
    render(await StatusRoute());
    const node = screen.getByTestId("status");
    expect(node).toHaveAttribute("data-snapshot", "null");
    expect(node).toHaveAttribute(
      "data-error",
      "Unable to load live status data.",
    );
    expect(setRequestLocale).not.toHaveBeenCalled();
  });
});
