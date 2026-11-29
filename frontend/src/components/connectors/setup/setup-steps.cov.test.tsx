import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  BasicStep,
  ReviewStep,
  ScopeStep,
} from "@/components/connectors/setup/ConnectorSetupSteps";
import {
  PermissionReviewStep,
  SCOPE_RISK_ICONS,
} from "@/components/connectors/setup/PermissionReviewStep";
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
  it("edits the name and account id and shows fallback provider copy", () => {
    const onChange = vi.fn();
    renderWithProviders(
      <BasicStep
        state={state()}
        onChange={onChange}
        onNext={vi.fn()}
        provider={provider({
          capabilities: {
            auth_type: "api_token",
            capabilities: ["acls"],
            notes: "Custom notes",
          },
        })}
      />,
    );
    expect(screen.getByText("Custom notes")).toBeInTheDocument();
    expect(screen.getByText("External account ID")).toBeInTheDocument();
    expect(screen.getByText("api token")).toBeInTheDocument();
    const name = screen.getByLabelText("Connection name");
    expect(name).toHaveAttribute(
      "placeholder",
      "Custom Source for Engineering",
    );
    fireEvent.change(name, { target: { value: "Eng" } });
    expect(onChange).toHaveBeenLastCalledWith({ display_name: "Eng" });
    fireEvent.change(screen.getByLabelText("External account ID"), {
      target: { value: "acme" },
    });
    expect(onChange).toHaveBeenLastCalledWith({ external_account_id: "acme" });
  });

  it("falls back to the generic provider text without notes", () => {
    renderWithProviders(
      <BasicStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider()}
      />,
    );
    expect(
      screen.getByText(
        "This provider is managed through the shared connector wizard.",
      ),
    ).toBeInTheDocument();
  });

  it("uses translated copy and tenant wording for Microsoft", () => {
    renderWithProviders(
      <BasicStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ key: "microsoft-sharepoint-onedrive" })}
      />,
    );
    expect(screen.getByText("Tenant / account ID")).toBeInTheDocument();
    expect(
      screen.getByText(/distinguish multiple Microsoft 365 tenants/),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Tenant / account ID")).toHaveAttribute(
      "placeholder",
      "contoso.onmicrosoft.com or user@contoso.com",
    );
  });

  it("uses the translated provider description when available", () => {
    renderWithProviders(
      <BasicStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ key: "notion", display_name: "Notion" })}
      />,
    );
    expect(
      screen.getByText(/Connect a Notion workspace and index pages/),
    ).toBeInTheDocument();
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
  it("shows the empty-schema message and no selection", () => {
    renderWithProviders(
      <ScopeStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ config_schema: { type: "object" } })}
      />,
    );
    expect(
      screen.getByText(
        "This provider does not require additional setup fields.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText("No explicit source scope selected."),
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
        provider={provider({
          config_schema: SCHEMA,
          capabilities: {
            auth_type: "api_token",
            capabilities: ["acls"],
            notes: null,
          },
        })}
      />,
    );
    // required marker + url validation
    expect(
      screen.getByText("Use an absolute http(s) URL."),
    ).toBeInTheDocument();
    expect(screen.getByText("*")).toBeInTheDocument();
    expect(screen.getByText("Free text")).toBeInTheDocument();
    // array chips
    expect(screen.getAllByText("a").length).toBeGreaterThan(0);
    expect(screen.getAllByText("b").length).toBeGreaterThan(0);
    // textarea sizing by kind
    expect(screen.getByLabelText("jql filter")).toHaveAttribute("rows", "4");
    expect(screen.getByLabelText("Labels")).toHaveAttribute("rows", "2");
    expect(screen.getByLabelText("notes")).toHaveAttribute("rows", "1");
    // summary lines
    expect(screen.getByText("Flag: enabled")).toBeInTheDocument();
    expect(
      screen.getByText(
        "ACL metadata will be captured for trust-aware citations.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("Enable flag plain")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("notes"), {
      target: { value: "hello" },
    });
    expect(onChange).toHaveBeenLastCalledWith({
      config_values: { ...config_values, notes: "hello" },
    });
    const checkbox = screen.getByRole("checkbox", { name: /Flag$/ });
    fireEvent.click(checkbox);
    expect(onChange).toHaveBeenLastCalledWith({
      config_values: { ...config_values, flag: false },
    });
  });

  it("reports a missing required field", () => {
    renderWithProviders(
      <ScopeStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ config_schema: SCHEMA })}
      />,
    );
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
    expect(screen.getByText("Page IDs")).toBeInTheDocument();
    expect(screen.getByLabelText("Page IDs")).toHaveAttribute(
      "placeholder",
      "page-id-1, page-id-2",
    );
    expect(
      screen.getAllByText("Import page comments as searchable items."),
    ).toHaveLength(2);
  });
});

describe("ReviewStep", () => {
  it("shows untitled, empty filter and direct-save text", () => {
    renderWithProviders(
      <ReviewStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider()}
      />,
    );
    expect(screen.getByText("Untitled connection")).toBeInTheDocument();
    expect(
      screen.getByText("No explicit source filter selected."),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/save the connection directly/),
    ).toBeInTheDocument();
    expect(screen.getByText("api token")).toBeInTheDocument();
  });

  it("shows the name, scope chips and OAuth next step", () => {
    renderWithProviders(
      <ReviewStep
        state={state({
          display_name: "Eng wiki",
          config_values: { base_url: "https://x.example.com" },
        })}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({
          config_schema: SCHEMA,
          capabilities: {
            auth_type: "oauth2",
            capabilities: [],
            notes: null,
          },
        })}
      />,
    );
    expect(screen.getByText("Eng wiki")).toBeInTheDocument();
    expect(
      screen.getByText("Base URL: https://x.example.com"),
    ).toBeInTheDocument();
    expect(screen.getByText(/start OAuth/)).toBeInTheDocument();
    expect(screen.getByText("oauth2")).toBeInTheDocument();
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
        scopeValues={{}}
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
    expect(onChange).toHaveBeenCalledWith({ ...state(), confirmed: true });
  });

  it("flags broad Google Drive scopes without a source filter", () => {
    renderWithProviders(
      <PermissionReviewStep
        state={state({ confirmed: true })}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ key: "google_drive" })}
        scopeValues={{}}
      />,
    );
    expect(
      screen.getByText("Broad permission scope detected"),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/entire organisation/)).toHaveLength(2);
    expect(screen.getByTestId("permission-review-confirm")).toBeChecked();
    expect(screen.getByText(/accept responsibility/)).toBeInTheDocument();
    expect(screen.getAllByText(SCOPE_RISK_ICONS.org_wide_access)).toHaveLength(
      2,
    );
  });

  it("shows clean scopes when a filter narrows Google Drive access", () => {
    renderWithProviders(
      <PermissionReviewStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ key: "google_drive" })}
        scopeValues={{ folder_ids: "abc" }}
      />,
    );
    expect(
      screen.queryByText("Broad permission scope detected"),
    ).not.toBeInTheDocument();
    expect(screen.getAllByText("check_circle")).toHaveLength(2);
  });

  it("lists Confluence scopes and warns about the broad content scope", () => {
    renderWithProviders(
      <PermissionReviewStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ key: "confluence" })}
        scopeValues={{}}
      />,
    );
    expect(screen.getByText("read:confluence-content.all")).toBeInTheDocument();
    expect(screen.getByText("offline_access")).toBeInTheDocument();
    expect(
      screen.getByText(/appears to grant broad read access/),
    ).toBeVisible();
  });

  it("lists Microsoft scopes", () => {
    renderWithProviders(
      <PermissionReviewStep
        state={state()}
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider({ key: "microsoft-sharepoint-onedrive" })}
        scopeValues={{}}
      />,
    );
    expect(screen.getByText("Files.Read.All")).toBeInTheDocument();
    expect(screen.getByText("Sites.Read.All")).toBeInTheDocument();
  });

  it("treats a missing confirmed flag as unchecked", () => {
    renderWithProviders(
      <PermissionReviewStep
        state={
          {
            display_name: "",
            external_account_id: "",
            config_values: {},
          } as never
        }
        onChange={vi.fn()}
        onNext={vi.fn()}
        provider={provider()}
        scopeValues={{}}
      />,
    );
    expect(screen.getByTestId("permission-review-confirm")).not.toBeChecked();
  });
});
