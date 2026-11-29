import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  archiveOrganization: vi.fn(),
  deleteOrganization: vi.fn(),
  exportOrganizationData: vi.fn(),
  transferOwnership: vi.fn(),
}));

vi.mock("@/lib/api/organization", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/organization")>()),
  archiveOrganization: () => api.archiveOrganization(),
  deleteOrganization: () => api.deleteOrganization(),
  exportOrganizationData: () => api.exportOrganizationData(),
  transferOwnership: (...a: unknown[]) => api.transferOwnership(...a),
}));

import { DangerZoneSection } from "@/components/settings/organization/DangerZoneSection";
import {
  formatDate,
  ingestionToForm,
  profileToForm,
  SaveFeedback,
  settingsToForm,
  ToggleSwitch,
  toNullableNumber,
} from "@/components/settings/organization/orgSettingsShared";
import { getApiErrorMessage, normalizeApiError } from "@/lib/api/errors";
import type { OrganizationCapabilities } from "@/lib/api/organization";
import { renderWithProviders } from "@/test/render";

const CAPABILITIES: OrganizationCapabilities = {
  profileEnabled: false,
  settingsEnabled: false,
  ingestionEnabled: false,
  transferOwnershipEnabled: true,
  archiveEnabled: true,
  exportEnabled: true,
  deleteEnabled: true,
};

const confirm = vi.fn<(message?: string) => boolean>();

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  api.archiveOrganization.mockResolvedValue(undefined);
  api.deleteOrganization.mockResolvedValue(undefined);
  api.exportOrganizationData.mockResolvedValue({ download_url: null });
  api.transferOwnership.mockResolvedValue(undefined);
  confirm.mockReset().mockReturnValue(true);
  vi.spyOn(window, "confirm").mockImplementation(confirm);
});

afterEach(() => {
  vi.restoreAllMocks();
});

function renderZone(
  session: { organizationName?: string | null } | null = {
    organizationName: "Acme",
  },
) {
  return renderWithProviders(
    <DangerZoneSection capabilities={CAPABILITIES} session={session} />,
  );
}

const button = (name: string) => screen.getByRole("button", { name });

function fillTarget(value: string) {
  fireEvent.change(screen.getByLabelText("Target user ID"), {
    target: { value },
  });
}

const ACTIONS = [
  ["Transfer ownership", "transferOwnership"],
  ["Archive", "archiveOrganization"],
  ["Export data", "exportOrganizationData"],
  ["Delete", "deleteOrganization"],
] as const;

describe("DangerZoneSection", () => {
  it.each(ACTIONS)("does nothing when %s is not confirmed", (name, method) => {
    confirm.mockReturnValue(false);
    renderZone();
    fillTarget("user-9");
    fireEvent.click(button(name));
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(api[method]).not.toHaveBeenCalled();
  });

  it.each(ACTIONS)(
    "shows the API error when %s fails",
    async (name, method) => {
      const error = normalizeApiError({ status: 500, payload: {} });
      api[method].mockRejectedValue(error);
      renderZone();
      fillTarget("user-9");
      fireEvent.click(button(name));
      expect(
        await screen.findByText(getApiErrorMessage(error)),
      ).toBeInTheDocument();
    },
  );

  it("transfers ownership to the trimmed user and clears the field", async () => {
    renderZone();
    fillTarget("  user-9  ");
    fireEvent.click(button("Transfer ownership"));
    expect(
      await screen.findByText("Ownership transfer initiated."),
    ).toBeInTheDocument();
    expect(confirm).toHaveBeenCalledWith(
      'Transfer ownership to user "user-9"? You will be downgraded to admin.',
    );
    expect(api.transferOwnership).toHaveBeenCalledWith("user-9");
    expect(screen.getByLabelText("Target user ID")).toHaveValue("");
  });

  it("confirms a successful archive", async () => {
    renderZone();
    fireEvent.click(button("Archive"));
    expect(
      await screen.findByText("Workspace archived successfully."),
    ).toBeInTheDocument();
  });

  it.each([
    [null, "Export request submitted. You will be notified when it is ready."],
    [
      "https://files.example.com/e.zip",
      "Export ready. Download URL: https://files.example.com/e.zip",
    ],
  ])("reports an export with download url %s", async (url, message) => {
    api.exportOrganizationData.mockResolvedValue({ download_url: url });
    renderZone();
    fireEvent.click(button("Export data"));
    expect(await screen.findByText(message)).toBeInTheDocument();
  });

  it.each([
    [{ organizationName: "Acme" }, "Acme"],
    [null, "this organization"],
  ])("names the organization before deleting (%#)", async (session, name) => {
    renderZone(session);
    fireEvent.click(button("Delete"));
    expect(confirm.mock.calls[0][0]).toContain(`Permanently delete "${name}"?`);
    expect(
      await screen.findByText(/^Organization deletion initiated/),
    ).toBeInTheDocument();
  });

  it.each([
    ["Transfer ownership", "transferOwnership", "Transferring…"],
    ["Archive", "archiveOrganization", "Archiving…"],
    ["Export data", "exportOrganizationData", "Requesting…"],
    ["Delete", "deleteOrganization", "Deleting…"],
  ] as const)(
    "locks every action while %s is pending",
    async (name, method, pending) => {
      api[method].mockReturnValue(new Promise(() => undefined));
      renderZone();
      fillTarget("user-9");
      fireEvent.click(button(name));
      await waitFor(() => expect(button(pending)).toBeDisabled());
      for (const other of screen.getAllByRole("button")) {
        expect(other).toBeDisabled();
      }
      expect(screen.getByLabelText("Target user ID")).toBeDisabled();
    },
  );
});

describe("organization settings helpers", () => {
  it("accepts only positive finite numbers", () => {
    expect(toNullableNumber("  ")).toBeNull();
    expect(toNullableNumber("abc")).toBeNull();
    expect(toNullableNumber("0")).toBeNull();
    expect(toNullableNumber("-3")).toBeNull();
    expect(toNullableNumber(" 30 ")).toBe(30);
  });

  it("formats missing dates and falls back to the raw value", () => {
    expect(formatDate(null)).toBe("Not available");
    vi.spyOn(Date.prototype, "toLocaleDateString").mockImplementation(() => {
      throw new RangeError("bad locale");
    });
    expect(formatDate("2026-01-02")).toBe("2026-01-02");
  });

  it("maps missing optional values to empty form fields", () => {
    expect(
      profileToForm({
        id: null,
        name: "Acme",
        slug: "acme",
        primary_domain: null,
        domain_allowlist: ["a.com", "b.com"],
        support_email: null,
        description: null,
        created_at: null,
        plan: null,
      }),
    ).toEqual({
      name: "Acme",
      slug: "acme",
      primaryDomain: "",
      domainAllowlist: "a.com, b.com",
      supportEmail: "",
      description: "",
    });
    const settings = settingsToForm({
      default_member_role: "viewer",
      invite_only: true,
      allowed_email_domains: [],
      default_document_visibility: "public",
      default_collection: "general",
      retention_days: 30,
      source_download: "none",
      evaluation_access: false,
      agentic_access: false,
      mcp_access: false,
      analytics_enabled: false,
    });
    expect(settings.defaultCollection).toBe("general");
    expect(settings.retentionDays).toBe("30");
    const ingestion = ingestionToForm({
      allowed_file_types: [],
      max_upload_size_mb: 10,
      max_page_count: null,
      duplicate_handling: "allow",
      auto_index: false,
      reindex_policy: "manual",
      retry_policy: "never",
      default_metadata_tags: ["x"],
    });
    expect(ingestion.maxUploadSizeMb).toBe("10");
    expect(ingestion.maxPageCount).toBe("");
  });

  it("toggles the switch and respects the disabled state", () => {
    const onChange = vi.fn();
    const view = render(<ToggleSwitch checked onChange={onChange} />);
    fireEvent.click(screen.getByRole("switch"));
    expect(onChange).toHaveBeenCalledWith(false);
    view.rerender(
      <ToggleSwitch checked={false} onChange={onChange} disabled />,
    );
    expect(screen.getByRole("switch")).toBeDisabled();
    expect(screen.getByRole("switch")).toHaveClass("cursor-not-allowed");
  });

  it("styles save feedback by tone", () => {
    const view = render(<SaveFeedback state={null} />);
    expect(view.container).toBeEmptyDOMElement();
    view.rerender(<SaveFeedback state={{ tone: "error", message: "No" }} />);
    expect(screen.getByText("No")).toHaveClass("text-rose-800");
    view.rerender(<SaveFeedback state={{ tone: "success", message: "Ok" }} />);
    expect(screen.getByText("Ok")).toHaveClass("text-emerald-800");
  });
});
