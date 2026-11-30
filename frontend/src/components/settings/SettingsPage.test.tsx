import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SettingsPage } from "@/components/settings/SettingsPage";
import type { SessionState } from "@/lib/auth-session";
import type { SettingsPreferences } from "@/lib/settings-preferences";
import type { TeamCapabilities } from "@/lib/api/team";

const mockState = vi.hoisted(() => ({
  authState: { status: "authenticated", session: null } as SessionState,
  signOut: vi.fn(),
  replace: vi.fn(),
  tab: null as string | null,
}));

const mockPreferencesApi = vi.hoisted(() => ({
  loadSettingsPreferences: vi.fn(),
  persistSettingsPreferences: vi.fn(),
}));

const mockTeamApi = vi.hoisted(() => ({
  capabilities: {
    listMembersEnabled: false,
    inviteEnabled: false,
    updateRoleEnabled: false,
    removeMemberEnabled: false,
  } satisfies TeamCapabilities,
  listTeamMembers: vi.fn(),
  inviteTeamMember: vi.fn(),
  updateTeamMemberRole: vi.fn(),
  removeTeamMember: vi.fn(),
}));

const mockChunkingApi = vi.hoisted(() => ({
  getChunkingStrategyCatalog: vi.fn(),
  listChunkingProfiles: vi.fn(),
}));

const mockProfileApi = vi.hoisted(() => ({
  getMe: vi.fn(),
  updateMe: vi.fn(),
  uploadAvatar: vi.fn(),
  removeAvatar: vi.fn(),
  signOutAllDevices: vi.fn(),
  deletePersonalAccount: vi.fn(),
  changePassword: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: mockState.authState,
    setAuthenticatedSession: vi.fn(),
    signOut: mockState.signOut,
  }),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: mockState.replace,
  }),
  useSearchParams: () => ({
    get: (key: string) => (key === "tab" ? mockState.tab : null),
  }),
}));

vi.mock("@/lib/settings-preferences", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/settings-preferences")
  >("@/lib/settings-preferences");

  return {
    ...actual,
    loadSettingsPreferences: () => mockPreferencesApi.loadSettingsPreferences(),
    persistSettingsPreferences: (preferences: SettingsPreferences) =>
      mockPreferencesApi.persistSettingsPreferences(preferences),
  };
});

vi.mock("@/lib/schemas/settings", async () => {
  const actual = await vi.importActual<typeof import("@/lib/schemas/settings")>(
    "@/lib/schemas/settings",
  );
  return {
    ...actual,
    loadProfileUiPreferences: () => actual.createDefaultProfileUiPreferences(),
    saveProfileUiPreferences: vi.fn(),
  };
});

vi.mock("@/lib/api/profile", () => ({
  getProfileCapabilities: () => ({
    meEnabled: false,
    preferencesEnabled: false,
    signOutAllDevicesEnabled: false,
    deleteAccountEnabled: false,
    avatarEnabled: false,
    changePasswordEnabled: false,
  }),
  getMe: (...args: unknown[]) => mockProfileApi.getMe(...args),
  updateMe: (...args: unknown[]) => mockProfileApi.updateMe(...args),
  uploadAvatar: (...args: unknown[]) => mockProfileApi.uploadAvatar(...args),
  removeAvatar: (...args: unknown[]) => mockProfileApi.removeAvatar(...args),
  signOutAllDevices: (...args: unknown[]) =>
    mockProfileApi.signOutAllDevices(...args),
  deletePersonalAccount: (...args: unknown[]) =>
    mockProfileApi.deletePersonalAccount(...args),
  changePassword: (...args: unknown[]) =>
    mockProfileApi.changePassword(...args),
}));

vi.mock("@/lib/api/team", () => ({
  getTeamCapabilities: () => mockTeamApi.capabilities,
  listTeamMembers: (...args: unknown[]) => mockTeamApi.listTeamMembers(...args),
  inviteTeamMember: (...args: unknown[]) =>
    mockTeamApi.inviteTeamMember(...args),
  updateTeamMemberRole: (...args: unknown[]) =>
    mockTeamApi.updateTeamMemberRole(...args),
  removeTeamMember: (...args: unknown[]) =>
    mockTeamApi.removeTeamMember(...args),
  isTeamEndpointUnavailableError: () => false,
}));

vi.mock("@/lib/api/chunking-profiles", () => ({
  getChunkingStrategyCatalog: () =>
    mockChunkingApi.getChunkingStrategyCatalog(),
  listChunkingProfiles: () => mockChunkingApi.listChunkingProfiles(),
}));

vi.mock("@/lib/api/security", () => ({
  getSecurityCapabilities: () => ({
    sessionsEnabled: false,
    revokeSessionEnabled: false,
    revokeAllSessionsEnabled: false,
    loginPolicyEnabled: false,
    postureEnabled: false,
    auditEnabled: false,
    auditExportEnabled: false,
  }),
  getSessions: vi.fn(),
  revokeSession: vi.fn(),
  revokeAllOtherSessions: vi.fn(),
  getLoginPolicy: vi.fn(),
  updateLoginPolicy: vi.fn(),
  getSecurityPosture: vi.fn(),
  getRecentAuditEvents: vi.fn(),
}));

vi.mock("@/lib/api/request", async () => {
  const actual =
    await vi.importActual<typeof import("@/lib/api/request")>(
      "@/lib/api/request",
    );
  return {
    ...actual,
    getJwtExpirationTimeMs: () => null,
  };
});

vi.mock("@/lib/runtime-config", () => ({
  getFrontendRuntimeConfig: () => ({
    apiUrl: "http://localhost:8000/api/v1",
    appUrl: "http://localhost:3000",
    authProvider: "app",
    authProviderRaw: "app",
    features: {
      developerMode: false,
      feedback: false,
      exports: false,
      unavailableBackendEndpoints: false,
    },
  }),
}));

const FULL_PREFERENCES: SettingsPreferences = {
  defaultTopK: 5,
  confidenceThreshold: 70,
  rerankEnabled: true,
  developerMode: false,
  answerDetailLevel: "standard",
  showConfidenceScore: false,
  expandCitations: false,
  notifications: {
    productUpdates: true,
    securityAlerts: true,
    documentProcessing: true,
    failedIndexing: true,
    evaluationCompletion: true,
    billingWarnings: true,
  },
};

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <SettingsPage />
    </QueryClientProvider>,
  );
}

describe("SettingsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockState.tab = null;
    mockState.signOut.mockResolvedValue(undefined);
    mockTeamApi.capabilities = {
      listMembersEnabled: false,
      inviteEnabled: false,
      updateRoleEnabled: false,
      removeMemberEnabled: false,
    };

    mockState.authState = {
      status: "authenticated",
      session: {
        userId: "user-1",
        email: "member@example.com",
        role: "member",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-1",
        refreshToken: "refresh-1",
      },
    };

    mockPreferencesApi.loadSettingsPreferences.mockResolvedValue(
      FULL_PREFERENCES,
    );
    mockProfileApi.getMe.mockResolvedValue({
      id: "user-1",
      email: "member@example.com",
      name: "Member User",
      avatarUrl: null,
      createdAt: null,
    });

    mockPreferencesApi.persistSettingsPreferences.mockResolvedValue({
      preferences: {
        ...FULL_PREFERENCES,
        defaultTopK: 7,
        rerankEnabled: false,
        developerMode: true,
      } satisfies SettingsPreferences,
      persistenceScope: "remote",
    });
    mockChunkingApi.getChunkingStrategyCatalog.mockReset();
    mockChunkingApi.listChunkingProfiles.mockReset();
    mockChunkingApi.getChunkingStrategyCatalog.mockResolvedValue({
      strategies: [
        {
          name: "adaptive_hybrid",
          display_name: "Adaptive Hybrid",
          description: "Adaptive default.",
          suitable_for: ["mixed content"],
          requires_page_structure: false,
          supports_hierarchical: false,
        },
      ],
      default_config: {
        strategy: "adaptive_hybrid",
        chunk_size_tokens: 700,
        chunk_overlap_tokens: 120,
        language: null,
        min_tokens: 88,
        strategy_options: {},
      },
      feature_chunking_profiles_enabled: true,
    });
    mockChunkingApi.listChunkingProfiles.mockResolvedValue({
      profiles: [
        {
          profile_id: "profile-1",
          organization_id: "org-1",
          name: "Operations Default",
          slug: "operations-default",
          config: {
            strategy: "adaptive_hybrid",
            chunk_size_tokens: 700,
            chunk_overlap_tokens: 120,
            language: "en",
            min_tokens: 88,
            strategy_options: {},
          },
          is_default: true,
          is_system: false,
          created_at: "2026-05-20T08:00:00Z",
          updated_at: "2026-05-20T08:00:00Z",
          created_by_user_id: "user-2",
          updated_by_user_id: "user-2",
        },
      ],
      total: 1,
      has_org_default: true,
    });
  });

  it("renders tab navigation with all four tabs", () => {
    renderPage();

    expect(
      screen.getByRole("tablist", { name: "Settings navigation" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Profile" })).toBeInTheDocument();
    expect(
      screen.getByRole("tab", { name: "Organization" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Security" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Billing" })).toBeInTheDocument();
  });

  it("does not render a second h1 next to the app shell page title", () => {
    renderPage();

    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
    expect(
      screen.getByRole("heading", { level: 2, name: "Settings" }),
    ).toBeInTheDocument();
  });

  it("renders the Profile tab content inside the panel its tab controls", () => {
    renderPage();

    const tab = screen.getByRole("tab", { name: "Profile" });
    const panel = screen.getByRole("tabpanel");
    expect(panel).toHaveAttribute("id", tab.getAttribute("aria-controls"));
    expect(panel).toHaveAttribute("aria-labelledby", tab.id);
  });

  it("defaults to the Profile tab when no tab param is set", async () => {
    renderPage();

    expect(screen.getByRole("tab", { name: "Profile" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(
      await screen.findByRole("region", { name: "Account identity section" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("region", { name: "Personal preferences section" }),
    ).toBeInTheDocument();
  });

  it("shows Profile tab content at ?tab=profile", async () => {
    mockState.tab = "profile";
    renderPage();

    expect(
      await screen.findByRole("region", { name: "Account identity section" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("region", { name: "Personal preferences section" }),
    ).toBeInTheDocument();
  });

  it("shows Organization tab content at ?tab=organization", async () => {
    mockState.tab = "organization";
    renderPage();

    expect(
      await screen.findByRole("region", { name: "Organization section" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("region", { name: "Workspace defaults section" }),
    ).toBeInTheDocument();
  });

  it("shows Security tab content at ?tab=security", async () => {
    mockState.tab = "security";
    renderPage();

    expect(
      await screen.findByRole("region", {
        name: "Authentication diagnostics section",
      }),
    ).toBeInTheDocument();
  });

  it("shows Billing tab as selected at ?tab=billing", async () => {
    mockState.tab = "billing";
    renderPage();

    expect(await screen.findByRole("tab", { name: "Billing" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    // Wait for the lazily loaded tab itself (a member sees the restricted state), so the
    // test does not end while its import is still pending.
    expect(await screen.findByText("Billing restricted")).toBeInTheDocument();
  });

  it("falls back to Profile tab for invalid tab param", async () => {
    mockState.tab = "invalid-tab-value";
    renderPage();

    expect(
      await screen.findByRole("region", { name: "Account identity section" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Profile" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("navigates to the clicked tab by updating the URL", async () => {
    renderPage();

    await userEvent.click(screen.getByRole("tab", { name: "Security" }));

    expect(mockState.replace).toHaveBeenCalledWith(
      "/settings?tab=security",
      expect.objectContaining({ scroll: false }),
    );
  });

  it("saves preferences via Update Profile button", async () => {
    renderPage();
    const slider = await screen.findByLabelText("Top-K Retrieval");

    fireEvent.change(slider, { target: { value: "9" } });
    await userEvent.click(
      screen.getByRole("button", { name: "Update Profile" }),
    );

    await waitFor(() => {
      expect(
        mockPreferencesApi.persistSettingsPreferences,
      ).toHaveBeenCalledTimes(1);
    });
    expect(
      await screen.findByText("Profile settings saved successfully."),
    ).toBeInTheDocument();
  });

  it("supports save and discard flow for unsaved preferences", async () => {
    renderPage();
    const slider = await screen.findByLabelText("Top-K Retrieval");

    fireEvent.change(slider, { target: { value: "7" } });
    await userEvent.click(
      screen.getByRole("button", { name: "Update Profile" }),
    );

    await waitFor(() => {
      expect(
        mockPreferencesApi.persistSettingsPreferences,
      ).toHaveBeenCalledTimes(1);
    });
    expect(
      await screen.findByText("Profile settings saved successfully."),
    ).toBeInTheDocument();

    fireEvent.change(slider, { target: { value: "6" } });
    await userEvent.click(
      screen.getByRole("button", { name: "Discard Changes" }),
    );

    expect(
      (screen.getByLabelText("Top-K Retrieval") as HTMLInputElement).value,
    ).toBe("7");
  });

  it("renders permission-aware admin-only section for non-admin users", async () => {
    mockState.tab = "organization";
    renderPage();
    await screen.findByText("Admin-only controls");

    expect(screen.getByText("Admin controls restricted")).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Open admin surface" }),
    ).not.toBeInTheDocument();
  });

  it("shows admin controls for admin role", async () => {
    mockState.tab = "organization";
    mockState.authState = {
      status: "authenticated",
      session: {
        userId: "user-2",
        email: "admin@example.com",
        role: "admin",
        organizationId: "org-1",
        organizationName: "Org One",
        accessToken: "token-2",
        refreshToken: "refresh-2",
      },
    };

    renderPage();

    await screen.findByText("Admin-only controls");
    expect(
      screen.getByRole("link", { name: "Open admin surface" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Admin controls restricted"),
    ).not.toBeInTheDocument();
  });

  it("uses the shared logout flow from the profile tab", async () => {
    mockState.tab = "profile";
    renderPage();
    await screen.findByRole("region", { name: "Account actions section" });

    await userEvent.click(screen.getByRole("button", { name: /^Sign out$/ }));

    await waitFor(() => {
      expect(mockState.signOut).toHaveBeenCalledTimes(1);
      expect(mockState.replace).toHaveBeenCalledWith(
        "/login?reason=signed_out",
      );
    });
  });
});
