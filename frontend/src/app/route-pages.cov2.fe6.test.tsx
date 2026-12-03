import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const { stub } = await vi.hoisted(async () => {
  const { createElement } = await import("react");
  return {
    stub: (id: string) => () => createElement("div", { "data-testid": id }),
  };
});

vi.mock("@/components/admin/AdminOrgMemoryPage", () => ({
  AdminOrgMemoryPage: stub("memory"),
}));
vi.mock("@/components/admin/AdminLandingPage", () => ({
  AdminLandingPage: stub("landing"),
}));
vi.mock("@/components/admin/bots/AdminBotsPage", () => ({
  AdminBotsPage: stub("bots"),
}));
vi.mock("@/components/admin/AdminFeedbackReviewPage", () => ({
  AdminFeedbackReviewPage: stub("feedback"),
}));
vi.mock("@/components/admin/AdminModelProviderPage", () => ({
  AdminModelProviderPage: stub("model"),
}));
vi.mock("@/components/admin/AdminWorkspacePortabilityPage", () => ({
  AdminWorkspacePortabilityPage: stub("portability"),
}));
vi.mock("@/components/admin/AdminModelKeysPage", () => ({
  AdminModelKeysPage: stub("modelkeys"),
}));
vi.mock("@/components/admin/AdminSecurityCenterPage", () => ({
  AdminSecurityCenterPage: stub("security"),
}));
vi.mock("@/components/admin/AdminTaxonomyPage", () => ({
  AdminTaxonomyPage: stub("taxonomy"),
}));
vi.mock("@/components/admin/AdminVectorIndexPage", () => ({
  AdminVectorIndexPage: stub("vector"),
}));
vi.mock("@/components/connectors/ConnectorsPage", () => ({
  ConnectorsPage: stub("connectors"),
}));
vi.mock("@/components/documents/DocumentsPage", () => ({
  DocumentsPage: stub("documents"),
}));
vi.mock("@/components/documents/DocumentDetailPage", () => ({
  DocumentDetailPage: ({ documentId }: { documentId: string }) => (
    <div data-testid="detail">{documentId}</div>
  ),
}));
vi.mock("@/components/connectors/ConnectorSetupPage", () => ({
  ConnectorSetupPage: ({ providerKey }: { providerKey: string }) => (
    <div data-testid="setup">{providerKey}</div>
  ),
}));

import MemoryPage, { metadata } from "./(app)/admin/memory/page";
import AdminRoutePage from "./(app)/admin/page";
import BotsPage from "./(app)/admin/bots/page";
import FeedbackPage from "./(app)/admin/feedback-review/page";
import ModelPage from "./(app)/admin/model-provider/page";
import ModelKeysPage from "./(app)/admin/model-keys/page";
import PortabilityPage from "./(app)/admin/portability/page";
import SecurityPage from "./(app)/admin/security-center/page";
import TaxonomyPage from "./(app)/admin/taxonomy/page";
import VectorPage from "./(app)/admin/vector-index/page";
import ConnectorsRoute from "./(app)/settings/connectors/page";
import DocumentsRoutePage from "./(app)/documents/page";
import DocumentDetailRoutePage from "./(app)/documents/[documentId]/page";
import SettingsConnectorNewPage from "./(app)/settings/connectors/new/[providerKey]/page";

describe("thin app route pages", () => {
  it("renders the org memory admin page with its metadata title", () => {
    render(<MemoryPage />);
    expect(screen.getByTestId("memory")).toBeInTheDocument();
    expect(metadata.title).toBe("Org Memory - Admin");
  });

  it.each([
    ["landing", AdminRoutePage],
    ["bots", BotsPage],
    ["feedback", FeedbackPage],
    ["model", ModelPage],
    ["modelkeys", ModelKeysPage],
    ["portability", PortabilityPage],
    ["security", SecurityPage],
    ["taxonomy", TaxonomyPage],
    ["vector", VectorPage],
    ["connectors", ConnectorsRoute],
    ["documents", DocumentsRoutePage],
  ])("renders the %s route component", (id, Page) => {
    render(<Page />);
    expect(screen.getByTestId(id)).toBeInTheDocument();
  });

  it("passes the awaited documentId to the detail page", async () => {
    const element = await DocumentDetailRoutePage({
      params: Promise.resolve({ documentId: "doc-42" }),
    });
    render(element);
    expect(screen.getByTestId("detail")).toHaveTextContent("doc-42");
    expect(element.key).toBe("doc-42");
  });

  it("decodes the provider key for the connector setup page", async () => {
    const element = await SettingsConnectorNewPage({
      params: Promise.resolve({ providerKey: "google%20drive" }),
    });
    render(element);
    expect(screen.getByTestId("setup")).toHaveTextContent("google drive");
  });
});
