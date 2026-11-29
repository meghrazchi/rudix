import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  getOrganizationProfile: vi.fn(),
  updateOrganizationProfile: vi.fn(),
  getOrganizationSettings: vi.fn(),
  updateOrganizationSettings: vi.fn(),
  getIngestionDefaults: vi.fn(),
  updateIngestionDefaults: vi.fn(),
}));

vi.mock("@/lib/api/organization", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/organization")>()),
  getOrganizationProfile: () => api.getOrganizationProfile(),
  updateOrganizationProfile: (...a: unknown[]) =>
    api.updateOrganizationProfile(...a),
  getOrganizationSettings: () => api.getOrganizationSettings(),
  updateOrganizationSettings: (...a: unknown[]) =>
    api.updateOrganizationSettings(...a),
  getIngestionDefaults: () => api.getIngestionDefaults(),
  updateIngestionDefaults: (...a: unknown[]) =>
    api.updateIngestionDefaults(...a),
}));

import { IngestionDefaultsSection } from "@/components/settings/organization/IngestionDefaultsSection";
import { OrgProfileSection } from "@/components/settings/organization/OrgProfileSection";
import { WorkspaceDefaultsSection } from "@/components/settings/organization/WorkspaceDefaultsSection";
import { getApiErrorMessage, normalizeApiError } from "@/lib/api/errors";
import type {
  IngestionDefaults,
  OrganizationCapabilities,
  OrganizationProfile,
  OrganizationSettings,
} from "@/lib/api/organization";
import { renderWithProviders } from "@/test/render";

const CAPABILITIES: OrganizationCapabilities = {
  profileEnabled: true,
  settingsEnabled: true,
  ingestionEnabled: true,
  transferOwnershipEnabled: false,
  archiveEnabled: false,
  exportEnabled: false,
  deleteEnabled: false,
};

const PROFILE: OrganizationProfile = {
  id: "org-1",
  name: "Acme",
  slug: "acme",
  primary_domain: null,
  domain_allowlist: [],
  support_email: null,
  description: null,
  created_at: null,
  plan: null,
};

const SETTINGS: OrganizationSettings = {
  default_member_role: "member",
  invite_only: false,
  allowed_email_domains: ["acme.com"],
  default_document_visibility: "private",
  default_collection: null,
  retention_days: null,
  source_download: "admins",
  evaluation_access: false,
  agentic_access: false,
  mcp_access: false,
  analytics_enabled: true,
};

const INGESTION: IngestionDefaults = {
  allowed_file_types: ["pdf"],
  max_upload_size_mb: null,
  max_page_count: null,
  duplicate_handling: "skip",
  auto_index: true,
  reindex_policy: "on_update",
  retry_policy: "once",
  default_metadata_tags: [],
};

const SESSION = { organizationId: "org-1", organizationName: "Acme" };

function serverError() {
  return normalizeApiError({ status: 500, payload: {} });
}

/** Collects unhandled rejections raised while `run` executes. */
async function captureUnhandled(run: () => Promise<void>): Promise<unknown[]> {
  const previous = process.listeners("unhandledRejection");
  process.removeAllListeners("unhandledRejection");
  const seen: unknown[] = [];
  process.on("unhandledRejection", (reason) => {
    seen.push(reason);
  });
  try {
    await run();
    await new Promise((resolve) => setTimeout(resolve, 20));
  } finally {
    process.removeAllListeners("unhandledRejection");
    for (const listener of previous) {
      process.on("unhandledRejection", listener);
    }
  }
  return seen;
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  api.getOrganizationProfile.mockResolvedValue(PROFILE);
  api.getOrganizationSettings.mockResolvedValue(SETTINGS);
  api.getIngestionDefaults.mockResolvedValue(INGESTION);
});

function renderWorkspace() {
  return renderWithProviders(
    <WorkspaceDefaultsSection capabilities={CAPABILITIES} isAdmin />,
  );
}

function renderIngestion() {
  return renderWithProviders(
    <IngestionDefaultsSection capabilities={CAPABILITIES} isAdmin />,
  );
}

function renderProfile(
  over: Partial<React.ComponentProps<typeof OrgProfileSection>> = {},
) {
  return renderWithProviders(
    <OrgProfileSection
      capabilities={CAPABILITIES}
      isAdmin
      session={SESSION}
      billingHref="/settings?tab=billing"
      {...over}
    />,
  );
}

const button = (name: string) => screen.getByRole("button", { name });

describe("WorkspaceDefaultsSection", () => {
  const save = "Save workspace defaults";

  it("sends every toggle and empty optional values as null", async () => {
    api.updateOrganizationSettings.mockResolvedValue({
      ...SETTINGS,
      invite_only: true,
    });
    renderWorkspace();
    await screen.findByDisplayValue("acme.com");
    for (const name of [
      "Invite-only mode",
      "Evaluation access",
      "Agentic access",
      "MCP access",
      "Analytics enabled",
    ]) {
      fireEvent.click(screen.getByRole("switch", { name }));
    }
    fireEvent.click(button(save));
    expect(
      await screen.findByText("Workspace defaults saved."),
    ).toBeInTheDocument();
    expect(api.updateOrganizationSettings).toHaveBeenCalledWith({
      ...SETTINGS,
      invite_only: true,
      evaluation_access: true,
      agentic_access: true,
      mcp_access: true,
      analytics_enabled: false,
    });
  });

  it("discards edits back to the loaded values", async () => {
    renderWorkspace();
    const domains = await screen.findByDisplayValue("acme.com");
    fireEvent.change(domains, { target: { value: "other.org" } });
    fireEvent.click(screen.getByRole("switch", { name: "MCP access" }));
    fireEvent.click(button("Discard"));
    expect(domains).toHaveValue("acme.com");
    expect(
      screen.getByRole("switch", { name: "MCP access" }),
    ).not.toBeChecked();
    expect(api.updateOrganizationSettings).not.toHaveBeenCalled();
  });

  it("does not save values that fail validation", async () => {
    api.getOrganizationSettings.mockResolvedValue({
      ...SETTINGS,
      default_member_role: "superuser",
    });
    renderWorkspace();
    await screen.findByDisplayValue("acme.com");
    await act(async () => {
      fireEvent.click(button(save));
    });
    expect(api.updateOrganizationSettings).not.toHaveBeenCalled();
  });

  it("disables actions while saving and reports a failure", async () => {
    let reject: (error: unknown) => void = () => undefined;
    api.updateOrganizationSettings.mockReturnValue(
      new Promise((_resolve, rej) => {
        reject = rej;
      }),
    );
    renderWorkspace();
    await screen.findByDisplayValue("acme.com");
    await captureUnhandled(async () => {
      fireEvent.click(button(save));
      await waitFor(() => expect(button(save)).toHaveTextContent("Saving…"));
      expect(button("Discard")).toBeDisabled();
      reject(serverError());
      expect(
        await screen.findByText(getApiErrorMessage(serverError())),
      ).toBeInTheDocument();
    });
  });

  it("does not leak a rejection when saving fails", async () => {
    api.updateOrganizationSettings.mockRejectedValue(serverError());
    renderWorkspace();
    await screen.findByDisplayValue("acme.com");
    const unhandled = await captureUnhandled(async () => {
      fireEvent.click(button(save));
      await screen.findByText(getApiErrorMessage(serverError()));
    });
    expect(unhandled).toEqual([]);
  });

  it("retries a failed load", async () => {
    api.getOrganizationSettings.mockRejectedValueOnce(serverError());
    renderWorkspace();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByDisplayValue("acme.com")).toBeInTheDocument();
  });
});

describe("IngestionDefaultsSection", () => {
  const save = "Save ingestion defaults";

  it("sends the auto-index toggle and numeric limits", async () => {
    api.updateIngestionDefaults.mockResolvedValue(INGESTION);
    renderIngestion();
    await screen.findByDisplayValue("pdf");
    fireEvent.change(screen.getByLabelText("Max Upload Size (MB)"), {
      target: { value: "25" },
    });
    fireEvent.click(
      screen.getByRole("switch", { name: "Auto-index on upload" }),
    );
    fireEvent.click(button(save));
    expect(
      await screen.findByText("Ingestion defaults saved."),
    ).toBeInTheDocument();
    expect(api.updateIngestionDefaults).toHaveBeenCalledWith({
      ...INGESTION,
      max_upload_size_mb: 25,
      auto_index: false,
    });
  });

  it("discards edits back to the loaded values", async () => {
    renderIngestion();
    const types = await screen.findByDisplayValue("pdf");
    fireEvent.change(types, { target: { value: "txt" } });
    fireEvent.click(button("Discard"));
    expect(types).toHaveValue("pdf");
    expect(api.updateIngestionDefaults).not.toHaveBeenCalled();
  });

  it("does not save values that fail validation", async () => {
    api.getIngestionDefaults.mockResolvedValue({
      ...INGESTION,
      duplicate_handling: "merge",
    });
    renderIngestion();
    await screen.findByDisplayValue("pdf");
    await act(async () => {
      fireEvent.click(button(save));
    });
    expect(api.updateIngestionDefaults).not.toHaveBeenCalled();
  });

  it("disables actions while saving and reports a failure", async () => {
    let reject: (error: unknown) => void = () => undefined;
    api.updateIngestionDefaults.mockReturnValue(
      new Promise((_resolve, rej) => {
        reject = rej;
      }),
    );
    renderIngestion();
    await screen.findByDisplayValue("pdf");
    const unhandled = await captureUnhandled(async () => {
      fireEvent.click(button(save));
      await waitFor(() => expect(button(save)).toHaveTextContent("Saving…"));
      expect(button("Discard")).toBeDisabled();
      reject(serverError());
      expect(
        await screen.findByText(getApiErrorMessage(serverError())),
      ).toBeInTheDocument();
    });
    expect(unhandled).toEqual([]);
  });

  it("retries a failed load", async () => {
    api.getIngestionDefaults.mockRejectedValueOnce(serverError());
    renderIngestion();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByDisplayValue("pdf")).toBeInTheDocument();
  });

  it("marks the section as deployment-controlled when disabled", () => {
    renderWithProviders(
      <IngestionDefaultsSection
        capabilities={{ ...CAPABILITIES, ingestionEnabled: false }}
        isAdmin
      />,
    );
    expect(screen.getByText("Deployment-controlled")).toBeInTheDocument();
    expect(api.getIngestionDefaults).not.toHaveBeenCalled();
  });
});

describe("OrgProfileSection", () => {
  const save = "Save organization profile";

  it("sends cleared optional fields as null", async () => {
    api.updateOrganizationProfile.mockResolvedValue(PROFILE);
    renderProfile();
    await screen.findByDisplayValue("acme");
    // created date and plan are both missing
    expect(screen.getAllByText(/Not available/)).toHaveLength(2);
    fireEvent.click(button(save));
    expect(
      await screen.findByText("Organization profile saved."),
    ).toBeInTheDocument();
    expect(api.updateOrganizationProfile).toHaveBeenCalledWith({
      name: "Acme",
      slug: "acme",
      primary_domain: null,
      domain_allowlist: [],
      support_email: null,
      description: null,
    });
  });

  it("previews a blank name with a placeholder and discards it", async () => {
    renderProfile();
    await screen.findByDisplayValue("acme");
    const name = screen.getByLabelText("Name");
    fireEvent.change(name, { target: { value: "" } });
    expect(screen.getByText("Workspace name")).toBeInTheDocument();
    fireEvent.click(button("Discard"));
    expect(name).toHaveValue("Acme");
    expect(screen.queryByText("Workspace name")).toBeNull();
  });

  it("reports a failed save", async () => {
    api.updateOrganizationProfile.mockRejectedValue(serverError());
    renderProfile();
    await screen.findByDisplayValue("acme");
    const unhandled = await captureUnhandled(async () => {
      fireEvent.click(button(save));
      expect(
        await screen.findByText(getApiErrorMessage(serverError())),
      ).toBeInTheDocument();
    });
    expect(unhandled).toEqual([]);
  });

  it("retries a failed load", async () => {
    api.getOrganizationProfile.mockRejectedValueOnce(serverError());
    renderProfile();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByDisplayValue("acme")).toBeInTheDocument();
  });

  it("shows placeholders without a session or optional profile data", async () => {
    renderProfile({ session: null, isAdmin: false });
    expect(await screen.findByText("acme")).toBeInTheDocument();
    expect(screen.getAllByText("Not assigned")).toHaveLength(2);
    // domain, support email, description, created date and plan
    expect(screen.getAllByText("Not available")).toHaveLength(5);
    expect(
      screen.queryByRole("button", { name: "Copy organization ID" }),
    ).toBeNull();
  });

  it("resets the copied indicator after two seconds", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    renderProfile();
    await screen.findByDisplayValue("acme");
    vi.useFakeTimers();
    try {
      await act(async () => {
        fireEvent.click(button("Copy organization ID"));
      });
      expect(writeText).toHaveBeenCalledWith("org-1");
      expect(screen.getByText("Copied!")).toBeInTheDocument();
      act(() => {
        vi.advanceTimersByTime(2000);
      });
      expect(screen.queryByText("Copied!")).toBeNull();
      expect(screen.getByText("Copy")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});
