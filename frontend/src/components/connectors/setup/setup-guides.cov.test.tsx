import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AppSetupGuide } from "@/components/connectors/setup/AppSetupGuide";
import { ConfluenceSetupGuide } from "@/components/connectors/setup/ConfluenceSetupGuide";
import { GoogleDriveSetupGuide } from "@/components/connectors/setup/GoogleDriveSetupGuide";
import { MicrosoftSharePointOneDriveSetupGuide } from "@/components/connectors/setup/MicrosoftSetupGuide";
import { NotionSetupGuide } from "@/components/connectors/setup/NotionSetupGuide";
import type { ProviderSummary } from "@/lib/api/connector-providers";
import { renderWithProviders } from "@/test/render";

const runtime = vi.hoisted(() => ({
  apiUrl: "https://api.example.com/" as string | null,
}));

vi.mock("@/lib/runtime-config", () => ({
  getFrontendRuntimeConfig: () => {
    if (runtime.apiUrl === null) throw new Error("no runtime config");
    return { apiUrl: runtime.apiUrl };
  },
}));

const GUIDES = [
  {
    name: "Confluence",
    Component: ConfluenceSetupGuide,
    title: "Atlassian app setup required",
  },
  {
    name: "Google Drive",
    Component: GoogleDriveSetupGuide,
    title: "Google Cloud project setup required",
  },
  {
    name: "Microsoft",
    Component: MicrosoftSharePointOneDriveSetupGuide,
    title: "Microsoft 365 tenant setup required",
  },
  {
    name: "Notion",
    Component: NotionSetupGuide,
    title: "Notion integration setup required",
  },
] as const;

describe.each(GUIDES)("$name setup guide", ({ Component, title }) => {
  const writeText = vi.fn();

  beforeEach(() => {
    runtime.apiUrl = "https://api.example.com/";
    writeText.mockReset();
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
  });

  it("is collapsed until toggled and toggles back", () => {
    renderWithProviders(<Component />);
    const toggle = screen.getByRole("button", { name: new RegExp(title) });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(
      screen.queryByText("https://api.example.com/connectors/oauth/callback"),
    ).not.toBeInTheDocument();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
  });

  it("shows the callback URL without a trailing slash and copies it", () => {
    renderWithProviders(<Component />);
    fireEvent.click(screen.getByRole("button", { name: new RegExp(title) }));
    const url = "https://api.example.com/connectors/oauth/callback";
    expect(screen.getByText(url)).toBeInTheDocument();
    fireEvent.click(screen.getByTitle("Copy callback URL"));
    expect(writeText).toHaveBeenCalledWith(url);
    expect(screen.getAllByText(/read-only/i).length).toBeGreaterThan(0);
  });

  it("falls back to a placeholder URL when runtime config is unavailable", () => {
    runtime.apiUrl = null;
    renderWithProviders(<Component />);
    fireEvent.click(screen.getByRole("button", { name: new RegExp(title) }));
    const placeholder = "{API_BASE_URL}/connectors/oauth/callback";
    expect(screen.getByText(placeholder)).toBeInTheDocument();
    fireEvent.click(screen.getByTitle("Copy callback URL"));
    expect(writeText).toHaveBeenCalledWith(placeholder);
  });
});

describe("the guide all other sources share", () => {
  const provider = {
    key: "demo",
    display_name: "Demo",
    app_console_url: "https://console.demo.test/apps/new",
    app_scopes: ["files:read", "users:read"],
  } as ProviderSummary;

  it("names the source, its console, its scopes and the server setting", () => {
    renderWithProviders(<AppSetupGuide provider={provider} defaultOpen />);
    expect(
      screen.getByRole("button", { name: /Preparation for Demo/ }),
    ).toHaveAttribute("aria-expanded", "true");
    expect(
      screen.getByRole("link", { name: "console.demo.test" }),
    ).toHaveAttribute("href", "https://console.demo.test/apps/new");
    expect(screen.getByText(/files:read/)).toBeInTheDocument();
    expect(screen.getByText(/"provider_key":"demo"/)).toBeInTheDocument();
  });

  it("leaves out what a source does not have", () => {
    renderWithProviders(
      <AppSetupGuide
        provider={{ ...provider, app_console_url: null, app_scopes: undefined }}
        defaultOpen
      />,
    );
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.queryByText("Allow reading")).not.toBeInTheDocument();
  });
});
