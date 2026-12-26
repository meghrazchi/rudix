import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  BasicStep,
  ReviewStep,
  ScopeStep,
} from "@/components/connectors/setup/ConnectorSetupSteps";
import { PermissionReviewStep } from "@/components/connectors/setup/PermissionReviewStep";
import type { ConnectorSetupState } from "@/components/connectors/setup/types";
import { renderWithProviders } from "@/test/render";

function provider(overrides: Record<string, unknown> = {}) {
  return {
    key: "custom",
    display_name: "Custom Source",
    capabilities: {
      auth_type: "api_token",
      capabilities: [],
      notes: null,
    },
    config_schema: { type: "object", properties: {}, required: [] },
    ...overrides,
  } as never;
}

function state(overrides: Partial<ConnectorSetupState> = {}) {
  return {
    display_name: "",
    external_account_id: "",
    config_values: {},
    confirmed: false,
    ...overrides,
  } satisfies ConnectorSetupState;
}

describe("BasicStep", () => {
  it("edits the name and account id", () => {
    const onChange = vi.fn();
    renderWithProviders(
      <BasicStep
        state={state()}
        onChange={onChange}
        onNext={vi.fn()}
        provider={provider()}
      />,
    );
    const name = screen.getByLabelText("Connection name (required)");
    expect(name).toHaveAttribute(
      "placeholder",
      "Custom Source for Engineering",
    );
    fireEvent.change(name, { target: { value: "Eng" } });
    expect(onChange).toHaveBeenLastCalledWith({ display_name: "Eng" });
    const account = screen.getByLabelText("External account ID");
    expect(account).toHaveAccessibleDescription(
      /several accounts of the same source/,
    );
    fireEvent.change(account, { target: { value: "acme" } });
    expect(onChange).toHaveBeenLastCalledWith({ external_account_id: "acme" });
  });

  it("uses tenant wording for Microsoft", () => {
    renderWithProviders(
      <BasicStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ key: "microsoft-sharepoint-onedrive" })}
      />,
    );
    const account = screen.getByLabelText("Tenant / account ID");
    expect(account).toHaveAccessibleDescription(
      /several Microsoft 365 tenants/,
    );
    expect(account).toHaveAttribute(
      "placeholder",
      "contoso.onmicrosoft.com or user@contoso.com",
    );
  });
});

const SCHEMA = {
  type: "object",
  required: ["base_url"],
  properties: {
    base_url: { type: "string", format: "uri", title: "Base URL" },
    notes: { type: "string", description: "Free text" },
    jql_filter: { type: "string" },
    labels: { type: "array", title: "Labels" },
    flag: { type: "boolean", title: "Flag" },
    flag_plain: { type: "boolean" },
  },
};

describe("ScopeStep", () => {
  it("shows the empty-schema message", () => {
    renderWithProviders(
      <ScopeStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ config_schema: { type: "object" } })}
      />,
    );
    expect(
      screen.getByText("This source has no further settings."),
    ).toBeInTheDocument();
  });

  it("renders every field type, validates and emits changes", () => {
    const onChange = vi.fn();
    const config_values = {
      base_url: "ftp://bad",
      labels: "a, b",
      flag: true,
    };
    renderWithProviders(
      <ScopeStep
        state={state({ config_values })}
        onChange={onChange}
        onNext={vi.fn()}
        provider={provider({ config_schema: SCHEMA })}
      />,
    );
    // a problem is named once the field was visited
    const url = screen.getByLabelText("Base URL (required)");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.blur(url);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Use an absolute http(s) URL.",
    );
    fireEvent.change(url, { target: { value: "https://ok.example" } });
    expect(onChange).toHaveBeenLastCalledWith({
      config_values: { ...config_values, base_url: "https://ok.example" },
    });

    // lists and queries get room, short values one line
    const query = screen.getByLabelText("jql filter");
    expect(query).toHaveAttribute("rows", "4");
    expect(screen.getByLabelText("Labels")).toHaveAttribute("rows", "2");
    expect(screen.getByLabelText("notes").tagName).toBe("INPUT");
    expect(screen.getByText("Free text")).toBeInTheDocument();
    fireEvent.change(query, { target: { value: "project = A" } });
    expect(onChange).toHaveBeenLastCalledWith({
      config_values: { ...config_values, jql_filter: "project = A" },
    });

    expect(screen.getByLabelText("flag plain")).not.toBeChecked();
    fireEvent.click(screen.getByLabelText("Flag"));
    expect(onChange).toHaveBeenLastCalledWith({
      config_values: { ...config_values, flag: false },
    });
  });

  it("reports a missing required field after it was visited", () => {
    renderWithProviders(
      <ScopeStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ config_schema: SCHEMA })}
      />,
    );
    fireEvent.blur(screen.getByLabelText("Base URL (required)"));
    expect(screen.getByText("This field is required.")).toBeInTheDocument();
  });

  it("uses translated labels, descriptions and placeholders", () => {
    renderWithProviders(
      <ScopeStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({
          key: "notion",
          config_schema: {
            type: "object",
            properties: {
              page_ids: { type: "array" },
              include_comments: { type: "boolean" },
            },
          },
        })}
      />,
    );
    expect(screen.getByLabelText("Page IDs")).toHaveAttribute(
      "placeholder",
      "page-id-1, page-id-2",
    );
    expect(
      screen.getByText("Import page comments as searchable items."),
    ).toBeInTheDocument();
  });
});

describe("ReviewStep", () => {
  it("shows an empty filter and direct-save text", () => {
    renderWithProviders(
      <ReviewStep
        state={state({ display_name: "Plain" })}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider()}
      />,
    );
    expect(screen.getByText("Plain")).toBeInTheDocument();
    expect(
      screen.getByText("No filter: everything the account can open."),
    ).toBeInTheDocument();
    expect(
      screen.getByText("The connection is saved with these settings."),
    ).toBeInTheDocument();
  });

  it("shows the name, the scope and the OAuth next step", () => {
    renderWithProviders(
      <ReviewStep
        state={state({
          display_name: "Eng wiki",
          config_values: { base_url: "https://x.example.com", flag: true },
        })}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({
          config_schema: SCHEMA,
          capabilities: {
            auth_type: "oauth2",
            capabilities: ["acls"],
            notes: null,
          },
        })}
      />,
    );
    expect(screen.getByText("Eng wiki")).toBeInTheDocument();
    expect(
      screen.getByText("Base URL: https://x.example.com"),
    ).toBeInTheDocument();
    expect(screen.getByText("Flag: enabled")).toBeInTheDocument();
    expect(
      screen.getByText("Access rights are read along with the content."),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/sign in at the provider and give access/),
    ).toBeInTheDocument();
  });
});

describe("PermissionReviewStep", () => {
  it("lists no scopes for token-based providers and uses normal confirm text", () => {
    const onChange = vi.fn();
    renderWithProviders(
      <PermissionReviewStep
        state={state()}
        onChange={onChange}
        onNext={vi.fn()}
        provider={provider()}
      />,
    );
    expect(
      screen.getByText(/uses API token authentication/),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Broad permission scope detected"),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(/understand what data this connector/),
    ).toBeVisible();
    const box = screen.getByTestId("permission-review-confirm");
    expect(box).not.toBeChecked();
    fireEvent.click(box);
    expect(onChange).toHaveBeenCalledWith({ confirmed: true });
  });

  it("flags broad Google Drive scopes without a source filter", () => {
    renderWithProviders(
      <PermissionReviewStep
        state={state({ confirmed: true })}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ key: "google_drive" })}
      />,
    );
    expect(
      screen.getByText("Broad permission scope detected"),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/entire organisation/)).toHaveLength(2);
    expect(screen.getByTestId("permission-review-confirm")).toBeChecked();
    expect(screen.getByText(/accept responsibility/)).toBeInTheDocument();
  });

  it("shows clean scopes when a filter narrows Google Drive access", () => {
    renderWithProviders(
      <PermissionReviewStep
        state={state({ config_values: { folder_ids: "abc" } })}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ key: "google_drive" })}
      />,
    );
    expect(
      screen.queryByText("Broad permission scope detected"),
    ).not.toBeInTheDocument();
    expect(screen.getAllByText(/auth\/drive/)).toHaveLength(2);
    expect(screen.queryByText(/entire organisation/)).not.toBeInTheDocument();
  });

  it("lists Confluence scopes and warns about the broad content scope", () => {
    renderWithProviders(
      <PermissionReviewStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ key: "confluence" })}
      />,
    );
    expect(screen.getByText("read:confluence-content.all")).toBeInTheDocument();
    expect(screen.getByText("offline_access")).toBeInTheDocument();
    expect(
      screen.getByText(
        /“read:confluence-content.all” appears to grant broad read access/,
      ),
    ).toBeVisible();
  });

  it("lists Microsoft scopes", () => {
    renderWithProviders(
      <PermissionReviewStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ key: "microsoft-sharepoint-onedrive" })}
      />,
    );
    expect(screen.getByText("Files.Read.All")).toBeInTheDocument();
    expect(screen.getByText("Sites.Read.All")).toBeInTheDocument();
  });
});
