import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useOrganizationSection } from "@/components/admin/console/use-organization-section";
import { ChunkingProfilesSection } from "@/components/settings/ChunkingProfilesSection";
import { DangerZoneSection } from "@/components/settings/organization/DangerZoneSection";
import { IngestionDefaultsSection } from "@/components/settings/organization/IngestionDefaultsSection";
import { PromptTemplatesSection } from "@/components/settings/PromptTemplatesSection";
import type { SessionState } from "@/lib/auth-session";
import type {
  OrganizationCapabilities,
  OrganizationProfile,
  OrganizationSettings,
  IngestionDefaults,
} from "@/lib/api/organization";
import type { TeamCapabilities } from "@/lib/api/team";

// ── Mock: auth session ────────────────────────────────────────────────────────

const mockAuth = vi.hoisted(() => ({
  state: {
    status: "authenticated",
    session: null,
  } as SessionState,
  signOut: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: mockAuth.state, signOut: mockAuth.signOut }),
}));

// ── Mock: organization API ────────────────────────────────────────────────────

const mockOrgApi = vi.hoisted(() => ({
  capabilities: {
    profileEnabled: false,
    settingsEnabled: false,
    ingestionEnabled: false,
    transferOwnershipEnabled: false,
    archiveEnabled: false,
    exportEnabled: false,
    deleteEnabled: false,
  } as OrganizationCapabilities,
  getOrganizationProfile: vi.fn(),
  updateOrganizationProfile: vi.fn(),
  getOrganizationSettings: vi.fn(),
  updateOrganizationSettings: vi.fn(),
  getIngestionDefaults: vi.fn(),
  updateIngestionDefaults: vi.fn(),
  transferOwnership: vi.fn(),
  archiveOrganization: vi.fn(),
  exportOrganizationData: vi.fn(),
  deleteOrganization: vi.fn(),
}));

vi.mock("@/lib/api/organization", () => ({
  getOrganizationCapabilities: () => mockOrgApi.capabilities,
  getOrganizationProfile: (...args: unknown[]) =>
    mockOrgApi.getOrganizationProfile(...args),
  updateOrganizationProfile: (...args: unknown[]) =>
    mockOrgApi.updateOrganizationProfile(...args),
  getOrganizationSettings: (...args: unknown[]) =>
    mockOrgApi.getOrganizationSettings(...args),
  updateOrganizationSettings: (...args: unknown[]) =>
    mockOrgApi.updateOrganizationSettings(...args),
  getIngestionDefaults: (...args: unknown[]) =>
    mockOrgApi.getIngestionDefaults(...args),
  updateIngestionDefaults: (...args: unknown[]) =>
    mockOrgApi.updateIngestionDefaults(...args),
  transferOwnership: (...args: unknown[]) =>
    mockOrgApi.transferOwnership(...args),
  archiveOrganization: (...args: unknown[]) =>
    mockOrgApi.archiveOrganization(...args),
  exportOrganizationData: (...args: unknown[]) =>
    mockOrgApi.exportOrganizationData(...args),
  deleteOrganization: (...args: unknown[]) =>
    mockOrgApi.deleteOrganization(...args),
  isOrganizationEndpointUnavailableError: () => false,
}));

// ── Mock: team API ────────────────────────────────────────────────────────────

const mockTeamApi = vi.hoisted(() => ({
  capabilities: {
    listMembersEnabled: false,
    inviteEnabled: false,
    updateRoleEnabled: false,
    removeMemberEnabled: false,
  } as TeamCapabilities,
  listTeamMembers: vi.fn(),
  inviteTeamMember: vi.fn(),
  updateTeamMemberRole: vi.fn(),
  removeTeamMember: vi.fn(),
}));

const mockChunkingApi = vi.hoisted(() => ({
  getChunkingStrategyCatalog: vi.fn(),
  listChunkingProfiles: vi.fn(),
  createChunkingProfile: vi.fn(),
  updateChunkingProfile: vi.fn(),
  setDefaultChunkingProfile: vi.fn(),
  previewChunkingProfile: vi.fn(),
}));

const mockPromptTemplatesApi = vi.hoisted(() => ({
  createPromptTemplateDraft: vi.fn(),
  getPromptTemplate: vi.fn(),
  listPromptTemplateEvalResults: vi.fn(),
  listPromptTemplates: vi.fn(),
  previewPromptTemplate: vi.fn(),
  publishPromptTemplateVersion: vi.fn(),
  rollbackPromptTemplate: vi.fn(),
  submitPromptTemplateVersionForReview: vi.fn(),
  updatePromptTemplateVersion: vi.fn(),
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
  createChunkingProfile: (...args: unknown[]) =>
    mockChunkingApi.createChunkingProfile(...args),
  updateChunkingProfile: (...args: unknown[]) =>
    mockChunkingApi.updateChunkingProfile(...args),
  setDefaultChunkingProfile: (...args: unknown[]) =>
    mockChunkingApi.setDefaultChunkingProfile(...args),
  previewChunkingProfile: (...args: unknown[]) =>
    mockChunkingApi.previewChunkingProfile(...args),
}));

vi.mock("@/lib/api/prompt-templates", () => ({
  createPromptTemplateDraft: (...args: unknown[]) =>
    mockPromptTemplatesApi.createPromptTemplateDraft(...args),
  getPromptTemplate: (...args: unknown[]) =>
    mockPromptTemplatesApi.getPromptTemplate(...args),
  listPromptTemplateEvalResults: (...args: unknown[]) =>
    mockPromptTemplatesApi.listPromptTemplateEvalResults(...args),
  listPromptTemplates: (...args: unknown[]) =>
    mockPromptTemplatesApi.listPromptTemplates(...args),
  previewPromptTemplate: (...args: unknown[]) =>
    mockPromptTemplatesApi.previewPromptTemplate(...args),
  publishPromptTemplateVersion: (...args: unknown[]) =>
    mockPromptTemplatesApi.publishPromptTemplateVersion(...args),
  rollbackPromptTemplate: (...args: unknown[]) =>
    mockPromptTemplatesApi.rollbackPromptTemplate(...args),
  submitPromptTemplateVersionForReview: (...args: unknown[]) =>
    mockPromptTemplatesApi.submitPromptTemplateVersionForReview(...args),
  updatePromptTemplateVersion: (...args: unknown[]) =>
    mockPromptTemplatesApi.updatePromptTemplateVersion(...args),
}));

// ── Fixtures ──────────────────────────────────────────────────────────────────

const OWNER_SESSION: SessionState = {
  status: "authenticated",
  session: {
    userId: "user-1",
    email: "owner@example.com",
    role: "owner",
    organizationId: "org-123",
    organizationName: "Acme Corp",
  },
};

const ADMIN_SESSION: SessionState = {
  status: "authenticated",
  session: {
    userId: "user-2",
    email: "admin@example.com",
    role: "admin",
    organizationId: "org-123",
    organizationName: "Acme Corp",
  },
};

const MEMBER_SESSION: SessionState = {
  status: "authenticated",
  session: {
    userId: "user-3",
    email: "member@example.com",
    role: "member",
    organizationId: "org-123",
    organizationName: "Acme Corp",
  },
};

const PROFILE_FIXTURE: OrganizationProfile = {
  id: "org-123",
  name: "Acme Corp",
  slug: "acme-corp",
  primary_domain: "acme.com",
  domain_allowlist: ["acme.com", "partner.org"],
  support_email: "support@acme.com",
  description: "A great company.",
  created_at: "2024-01-15T10:00:00Z",
  plan: "Pro",
};

const SETTINGS_FIXTURE: OrganizationSettings = {
  default_member_role: "member",
  invite_only: false,
  allowed_email_domains: ["acme.com"],
  default_document_visibility: "private",
  default_collection: "general",
  retention_days: 90,
  source_download: "admins",
  evaluation_access: true,
  agentic_access: false,
  mcp_access: false,
  analytics_enabled: true,
};

const INGESTION_FIXTURE: IngestionDefaults = {
  allowed_file_types: ["pdf", "docx"],
  max_upload_size_mb: 50,
  max_page_count: 500,
  duplicate_handling: "skip",
  auto_index: true,
  reindex_policy: "on_update",
  retry_policy: "once",
  default_metadata_tags: ["internal"],
};

const PROMPT_TEMPLATE_FIXTURE = {
  prompt_template_id: "00000000-0000-0000-0000-000000000101",
  organization_id: "00000000-0000-0000-0000-000000000001",
  template_key: "answer_generation",
  name: "Answer Generation",
  description: "Generates grounded answers.",
  category: "rag",
  latest_version_number: 1,
  active_version_number: 1,
  active_version_id: "00000000-0000-0000-0000-000000000201",
  active_state: "published",
  active_published_at: "2026-06-01T08:00:00Z",
  eval_run_count: 1,
  created_by_id: null,
  updated_by_id: null,
  created_at: "2026-06-01T08:00:00Z",
  updated_at: "2026-06-01T08:00:00Z",
} as const;

const PROMPT_VERSION_FIXTURE = {
  version_id: "00000000-0000-0000-0000-000000000201",
  prompt_template_id: "00000000-0000-0000-0000-000000000101",
  template_key: "answer_generation",
  version_number: 1,
  state: "published",
  is_active: true,
  content: "Answer with {{ question }}.",
  variables: [{ name: "question", required: true }],
  variable_schema: {
    type: "object",
    required: ["question"],
    properties: { question: { type: "string" } },
  },
  preview_context: { question: "What is Rudix?" },
  change_note: "System default",
  source_version_number: null,
  created_by_id: null,
  reviewed_by_id: null,
  published_by_id: null,
  reviewed_at: null,
  published_at: "2026-06-01T08:00:00Z",
  created_at: "2026-06-01T08:00:00Z",
  updated_at: "2026-06-01T08:00:00Z",
} as const;

const PROMPT_EVAL_RESULTS_FIXTURE = {
  prompt_template_id: PROMPT_TEMPLATE_FIXTURE.prompt_template_id,
  template_key: "answer_generation",
  version_number: 1,
  items: [
    {
      evaluation_run_id: "00000000-0000-0000-0000-000000000301",
      evaluation_set_id: "00000000-0000-0000-0000-000000000401",
      run_name: "Regression run",
      status: "completed",
      summary: { overall_score: 0.92 },
      created_at: "2026-06-01T09:00:00Z",
      updated_at: "2026-06-01T09:05:00Z",
      started_at: "2026-06-01T09:00:00Z",
      completed_at: "2026-06-01T09:05:00Z",
    },
  ],
  total: 1,
  limit: 20,
  offset: 0,
} as const;

// ── Helpers ───────────────────────────────────────────────────────────────────

/** The sections on one page; the admin console spreads them over several. */
function Sections() {
  const { capabilities, isAdmin, isOwner, session } = useOrganizationSection();
  return (
    <>
      <IngestionDefaultsSection capabilities={capabilities} isAdmin={isAdmin} />
      <ChunkingProfilesSection />
      <PromptTemplatesSection />
      {isOwner ? (
        <DangerZoneSection capabilities={capabilities} session={session} />
      ) : null}
    </>
  );
}

function renderTab() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <Sections />
    </QueryClientProvider>,
  );
}

// ── Tests ─────────────────────────────────────────────────────────────────────

describe("organization settings sections", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockAuth.state = { ...MEMBER_SESSION };
    mockOrgApi.capabilities = {
      profileEnabled: false,
      settingsEnabled: false,
      ingestionEnabled: false,
      transferOwnershipEnabled: false,
      archiveEnabled: false,
      exportEnabled: false,
      deleteEnabled: false,
    };
    mockTeamApi.capabilities = {
      listMembersEnabled: false,
      inviteEnabled: false,
      updateRoleEnabled: false,
      removeMemberEnabled: false,
    };
    mockOrgApi.getOrganizationProfile.mockResolvedValue(PROFILE_FIXTURE);
    mockOrgApi.updateOrganizationProfile.mockResolvedValue(PROFILE_FIXTURE);
    mockOrgApi.getOrganizationSettings.mockResolvedValue(SETTINGS_FIXTURE);
    mockOrgApi.updateOrganizationSettings.mockResolvedValue(SETTINGS_FIXTURE);
    mockOrgApi.getIngestionDefaults.mockResolvedValue(INGESTION_FIXTURE);
    mockOrgApi.updateIngestionDefaults.mockResolvedValue(INGESTION_FIXTURE);
    mockOrgApi.transferOwnership.mockResolvedValue(undefined);
    mockOrgApi.archiveOrganization.mockResolvedValue(undefined);
    mockOrgApi.exportOrganizationData.mockResolvedValue({
      download_url: "https://example.com/export.zip",
    });
    mockOrgApi.deleteOrganization.mockResolvedValue(undefined);
    mockChunkingApi.getChunkingStrategyCatalog.mockReset();
    mockChunkingApi.listChunkingProfiles.mockReset();
    mockChunkingApi.createChunkingProfile.mockReset();
    mockChunkingApi.updateChunkingProfile.mockReset();
    mockChunkingApi.setDefaultChunkingProfile.mockReset();
    mockChunkingApi.previewChunkingProfile.mockReset();
    mockPromptTemplatesApi.createPromptTemplateDraft.mockReset();
    mockPromptTemplatesApi.getPromptTemplate.mockReset();
    mockPromptTemplatesApi.listPromptTemplateEvalResults.mockReset();
    mockPromptTemplatesApi.listPromptTemplates.mockReset();
    mockPromptTemplatesApi.previewPromptTemplate.mockReset();
    mockPromptTemplatesApi.publishPromptTemplateVersion.mockReset();
    mockPromptTemplatesApi.rollbackPromptTemplate.mockReset();
    mockPromptTemplatesApi.submitPromptTemplateVersionForReview.mockReset();
    mockPromptTemplatesApi.updatePromptTemplateVersion.mockReset();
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
          organization_id: "org-123",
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
    mockChunkingApi.previewChunkingProfile.mockResolvedValue({
      strategy_used: "page_aware",
      chunk_count: 6,
      min_tokens: 90,
      max_tokens: 210,
      avg_tokens: 153.5,
      total_tokens: 921,
      reason_codes: ["pdf_ocr_applied"],
      sample_chunks: [
        {
          chunk_index: 0,
          token_count: 180,
          section_path: "Handbook > Introduction",
          chunk_level: 0,
          is_parent: false,
        },
      ],
      warnings: [],
    });
    mockPromptTemplatesApi.listPromptTemplates.mockResolvedValue({
      items: [PROMPT_TEMPLATE_FIXTURE],
      total: 1,
      limit: 50,
      offset: 0,
    });
    mockPromptTemplatesApi.getPromptTemplate.mockResolvedValue({
      template: PROMPT_TEMPLATE_FIXTURE,
      active_version: PROMPT_VERSION_FIXTURE,
      versions: {
        prompt_template_id: PROMPT_TEMPLATE_FIXTURE.prompt_template_id,
        template_key: "answer_generation",
        items: [PROMPT_VERSION_FIXTURE],
        total: 1,
      },
      eval_results: PROMPT_EVAL_RESULTS_FIXTURE,
    });
    mockPromptTemplatesApi.listPromptTemplateEvalResults.mockResolvedValue(
      PROMPT_EVAL_RESULTS_FIXTURE,
    );
  });

  // ── Organization identity ─────────────────────────────────────────────────

  it("shows ingestion defaults section as unavailable when ingestionEnabled is false", async () => {
    mockAuth.state = { ...ADMIN_SESSION };
    renderTab();

    await screen.findByRole("region", {
      name: "Document and ingestion defaults section",
    });
    expect(
      screen.getByText(
        /ingestion defaults are not available.*deployment-controlled/i,
      ),
    ).toBeInTheDocument();
  });

  it("shows forbidden state for ingestion defaults when member", async () => {
    mockAuth.state = { ...MEMBER_SESSION };
    mockOrgApi.capabilities = {
      ...mockOrgApi.capabilities,
      ingestionEnabled: true,
    };

    renderTab();

    await screen.findByText("Ingestion defaults restricted");
    expect(
      screen.queryByRole("button", { name: "Save ingestion defaults" }),
    ).not.toBeInTheDocument();
  });

  it("shows chunking profile section as restricted for member", async () => {
    mockAuth.state = { ...MEMBER_SESSION };

    renderTab();

    expect(
      await screen.findByRole("region", { name: "Chunking profiles section" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Chunking profiles restricted"),
    ).toBeInTheDocument();
  });

  it("loads chunking profile defaults for admin", async () => {
    mockAuth.state = { ...ADMIN_SESSION };

    renderTab();

    expect(
      await screen.findByRole("heading", { name: "Chunking Profiles" }),
    ).toBeInTheDocument();
    expect(await screen.findByLabelText("Profile Name")).toHaveValue(
      "Operations Default",
    );
  });

  it("loads and shows editable ingestion defaults for admin when ingestionEnabled", async () => {
    mockAuth.state = { ...ADMIN_SESSION };
    mockOrgApi.capabilities = {
      ...mockOrgApi.capabilities,
      ingestionEnabled: true,
    };

    renderTab();

    expect(
      await screen.findByRole("button", { name: "Save ingestion defaults" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Allowed File Types")).toBeInTheDocument();
    expect(screen.getByLabelText("Duplicate Handling")).toBeInTheDocument();
  });

  it("saves ingestion defaults successfully", async () => {
    mockAuth.state = { ...ADMIN_SESSION };
    mockOrgApi.capabilities = {
      ...mockOrgApi.capabilities,
      ingestionEnabled: true,
    };

    renderTab();

    await screen.findByRole("button", { name: "Save ingestion defaults" });
    await userEvent.click(
      screen.getByRole("button", { name: "Save ingestion defaults" }),
    );

    await waitFor(() => {
      expect(mockOrgApi.updateIngestionDefaults).toHaveBeenCalledTimes(1);
    });
    expect(
      await screen.findByText("Ingestion defaults saved."),
    ).toBeInTheDocument();
  });

  // ── Admin controls ────────────────────────────────────────────────────────

  // ── Danger zone ───────────────────────────────────────────────────────────

  it("does not render danger zone for non-owner roles", async () => {
    mockAuth.state = { ...ADMIN_SESSION };
    renderTab();

    await screen.findAllByRole("heading");
    expect(
      screen.queryByRole("region", { name: "Danger zone section" }),
    ).not.toBeInTheDocument();
  });

  it("does not render danger zone for member", async () => {
    mockAuth.state = { ...MEMBER_SESSION };
    renderTab();

    await screen.findAllByRole("heading");
    expect(
      screen.queryByRole("region", { name: "Danger zone section" }),
    ).not.toBeInTheDocument();
  });

  it("renders danger zone section for owner", async () => {
    mockAuth.state = { ...OWNER_SESSION };
    renderTab();

    expect(
      await screen.findByRole("region", { name: "Danger zone section" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Danger Zone")).toBeInTheDocument();
  });

  it("shows unavailable state for danger zone actions when not configured", async () => {
    mockAuth.state = { ...OWNER_SESSION };
    renderTab();

    await screen.findByRole("region", { name: "Danger zone section" });
    const unavailables = screen.getAllByText("Unavailable");
    expect(unavailables.length).toBeGreaterThanOrEqual(4);
  });

  it("shows danger zone action buttons when capabilities are enabled", async () => {
    mockAuth.state = { ...OWNER_SESSION };
    mockOrgApi.capabilities = {
      profileEnabled: false,
      settingsEnabled: false,
      ingestionEnabled: false,
      transferOwnershipEnabled: true,
      archiveEnabled: true,
      exportEnabled: true,
      deleteEnabled: true,
    };

    renderTab();

    await screen.findByRole("region", { name: "Danger zone section" });
    expect(
      screen.getByRole("button", { name: "Transfer ownership" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Archive" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Export data" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete" })).toBeInTheDocument();
  });

  it("disables transfer ownership button when target user ID is empty", async () => {
    mockAuth.state = { ...OWNER_SESSION };
    mockOrgApi.capabilities = {
      ...mockOrgApi.capabilities,
      transferOwnershipEnabled: true,
    };

    renderTab();

    await screen.findByRole("region", { name: "Danger zone section" });
    expect(
      screen.getByRole("button", { name: "Transfer ownership" }),
    ).toBeDisabled();
  });
});
