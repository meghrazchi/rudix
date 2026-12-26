import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorSetupPage } from "@/components/connectors/ConnectorSetupPage";
import type { ProviderSummary } from "@/lib/api/connector-providers";

const mockApi = vi.hoisted(() => ({
  getProvider: vi.fn(),
  beginConnectorOAuthConnect: vi.fn(),
  createConnectorConnection: vi.fn(),
  push: vi.fn(),
}));

vi.mock("@/lib/api/connector-providers", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/connector-providers")>();
  return {
    ...actual,
    getProvider: (...args: unknown[]) => mockApi.getProvider(...args),
  };
});

vi.mock("@/lib/api/connectors", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/connectors")>();
  return {
    ...actual,
    beginConnectorOAuthConnect: (...args: unknown[]) =>
      mockApi.beginConnectorOAuthConnect(...args),
    createConnectorConnection: (...args: unknown[]) =>
      mockApi.createConnectorConnection(...args),
  };
});

vi.mock("@/components/connectors/setup/GoogleDriveSetupGuide", () => ({
  GoogleDriveSetupGuide: () => <div data-testid="guide-google" />,
}));
vi.mock("@/components/connectors/setup/NotionSetupGuide", () => ({
  NotionSetupGuide: () => <div data-testid="guide-notion" />,
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockApi.push }),
}));

// A provider without config properties or required list, as a minimal registry entry.
function makeProvider(
  key: string,
  authType: "api_token" | "oauth2" = "api_token",
): ProviderSummary {
  return {
    key,
    display_name: "Acme Source",
    enabled_by_default: true,
    has_oauth: authType === "oauth2",
    capabilities: {
      auth_type: authType,
      capabilities: [],
      rate_limits: [],
      export_formats: [],
      max_page_size: null,
      notes: null,
    },
    config_schema: { type: "object" } as ProviderSummary["config_schema"],
  };
}

async function completeWizard() {
  await screen.findByText("Connect Acme Source");
  await userEvent.click(screen.getByRole("button", { name: "Next" }));
  await userEvent.click(screen.getByRole("button", { name: "Next" }));
  await userEvent.click(screen.getByTestId("permission-review-confirm"));
  await userEvent.click(screen.getByRole("button", { name: "Next" }));
  await userEvent.click(
    screen.getByRole("button", { name: "Complete Connection" }),
  );
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("ConnectorSetupPage provider load failures", () => {
  it("offers a retry and the way back when loading fails", async () => {
    mockApi.getProvider.mockRejectedValue(new Error("registry offline"));
    render(<ConnectorSetupPage providerKey="acme" />);

    expect(
      await screen.findByRole("heading", {
        name: "This source could not be loaded",
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Back to connectors" }),
    ).toHaveAttribute("href", "/admin/sources/connectors");

    mockApi.getProvider.mockResolvedValue(makeProvider("acme"));
    await userEvent.click(
      screen.getByRole("button", { name: /try again|retry/i }),
    );
    expect(await screen.findByText("Connect Acme Source")).toBeInTheDocument();
  });

  it("explains an empty provider response", async () => {
    mockApi.getProvider.mockResolvedValue(null);
    render(<ConnectorSetupPage providerKey="acme" />);
    expect(
      await screen.findByText("No setup information is available for it."),
    ).toBeInTheDocument();
  });
});

describe("ConnectorSetupPage descriptions and guides", () => {
  it("uses the generic description without notes or translation", async () => {
    mockApi.getProvider.mockResolvedValue(makeProvider("acme"));
    render(<ConnectorSetupPage providerKey="acme" />);

    expect(
      await screen.findByText("Connect this source and choose what to sync."),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("guide-google")).not.toBeInTheDocument();
    expect(screen.queryByTestId("guide-notion")).not.toBeInTheDocument();
  });

  it.each([
    [
      "google_drive",
      "guide-google",
      "Connect Google Drive folders and shared drives while preserving permissions and source metadata.",
    ],
    [
      "notion",
      "guide-notion",
      "Connect a Notion workspace and index pages, databases, and searchable metadata.",
    ],
  ])("shows the %s guide and description", async (key, testId, text) => {
    mockApi.getProvider.mockResolvedValue(makeProvider(key));
    render(<ConnectorSetupPage providerKey={key} />);

    expect(await screen.findByTestId(testId)).toBeInTheDocument();
    expect(screen.getAllByText(text).length).toBeGreaterThan(0);
  });
});

describe("ConnectorSetupPage submission", () => {
  it("creates a connection with empty config and defaults", async () => {
    mockApi.getProvider.mockResolvedValue(makeProvider("acme"));
    mockApi.createConnectorConnection.mockResolvedValue({ id: "conn-9" });
    render(<ConnectorSetupPage providerKey="acme" />);

    await completeWizard();

    expect(mockApi.createConnectorConnection).toHaveBeenCalledWith({
      provider_key: "acme",
      display_name: "Acme Source",
      external_account_id: null,
      config: {},
    });
    await waitFor(() =>
      expect(mockApi.push).toHaveBeenCalledWith("/connectors/conn-9"),
    );
  });

  it("shows submitting state while the connection is created", async () => {
    mockApi.getProvider.mockResolvedValue(makeProvider("acme"));
    mockApi.createConnectorConnection.mockReturnValue(new Promise(() => {}));
    render(<ConnectorSetupPage providerKey="acme" />);

    await completeWizard();

    expect(
      await screen.findByRole("button", { name: "Connecting…" }),
    ).toBeDisabled();
  });

  it.each([
    ["api_token", "createConnectorConnection"],
    ["oauth2", "beginConnectorOAuthConnect"],
  ] as const)("shows the error of a failed %s submit", async (auth, method) => {
    mockApi.getProvider.mockResolvedValue(makeProvider("acme", auth));
    mockApi[method].mockRejectedValue(new Error("credentials rejected"));
    render(<ConnectorSetupPage providerKey="acme" />);

    await completeWizard();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "credentials rejected",
    );
    expect(
      screen.getByRole("button", { name: "Complete Connection" }),
    ).toBeEnabled();
    expect(mockApi.push).not.toHaveBeenCalled();
  });

  it("cancels back to the connectors list", async () => {
    mockApi.getProvider.mockResolvedValue(makeProvider("acme"));
    render(<ConnectorSetupPage providerKey="acme" />);

    await userEvent.click(
      await screen.findByRole("button", { name: "Cancel" }),
    );
    expect(mockApi.push).toHaveBeenCalledWith("/admin/sources/connectors");
  });
});
