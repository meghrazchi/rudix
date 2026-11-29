import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  createChunkingProfile: vi.fn(),
  getChunkingStrategyCatalog: vi.fn(),
  listChunkingProfiles: vi.fn(),
  previewChunkingProfile: vi.fn(),
  setDefaultChunkingProfile: vi.fn(),
  updateChunkingProfile: vi.fn(),
}));
const auth = vi.hoisted(() => ({
  role: "owner" as string | null,
}));

vi.mock("@/lib/api/chunking-profiles", () => ({
  createChunkingProfile: (...a: unknown[]) => api.createChunkingProfile(...a),
  getChunkingStrategyCatalog: () => api.getChunkingStrategyCatalog(),
  listChunkingProfiles: () => api.listChunkingProfiles(),
  previewChunkingProfile: (...a: unknown[]) => api.previewChunkingProfile(...a),
  setDefaultChunkingProfile: (...a: unknown[]) =>
    api.setDefaultChunkingProfile(...a),
  updateChunkingProfile: (...a: unknown[]) => api.updateChunkingProfile(...a),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: auth.role ? { role: auth.role } : null,
    },
  }),
}));

import { ChunkingProfilesSection } from "@/components/settings/ChunkingProfilesSection";
import { normalizeApiError } from "@/lib/api/errors";
import { renderWithProviders } from "@/test/render";

function config(over: Record<string, unknown> = {}) {
  return {
    strategy: "adaptive_hybrid",
    chunk_size_tokens: 700,
    chunk_overlap_tokens: 120,
    language: null,
    min_tokens: null,
    strategy_options: {},
    ...over,
  };
}

function catalog(over: Record<string, unknown> = {}) {
  return {
    strategies: [
      {
        name: "adaptive_hybrid",
        display_name: "Adaptive Hybrid",
        description: "Adaptive default.",
        suitable_for: ["mixed"],
        requires_page_structure: false,
        supports_hierarchical: false,
      },
      {
        name: "page_aware",
        display_name: "Page Aware",
        description: "Preserves page boundaries.",
        suitable_for: ["pdf", "docx"],
        requires_page_structure: true,
        supports_hierarchical: false,
      },
    ],
    default_config: config(),
    feature_chunking_profiles_enabled: true,
    ...over,
  };
}

function profile(over: Record<string, unknown> = {}) {
  return {
    profile_id: "p1",
    organization_id: "org-1",
    name: "Default one",
    slug: "default-one",
    config: config({ language: "en", min_tokens: 50 }),
    is_default: true,
    is_system: false,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    created_by_user_id: "u",
    updated_by_user_id: "u",
    ...over,
  };
}

function profiles(list: unknown[]) {
  return { profiles: list, total: list.length, has_org_default: true };
}

function preview(over: Record<string, unknown> = {}) {
  return {
    strategy_used: "page_aware",
    chunk_count: 3,
    min_tokens: 10,
    max_tokens: 99,
    avg_tokens: 50,
    total_tokens: 150,
    reason_codes: [],
    sample_chunks: [],
    warnings: [],
    ...over,
  };
}

// Regression (ChunkingProfilesSection.tsx save, preview and make-default
// handlers): failed mutations used to be awaited or voided without a catch,
// so every failure also surfaced as an unhandled promise rejection. The tests
// record those rejections so they can assert that none escape.
const unhandled: unknown[] = [];
const recordUnhandled = (reason: unknown) => {
  unhandled.push(reason);
};
let savedListeners: Array<(...args: unknown[]) => void> = [];

beforeEach(() => {
  unhandled.length = 0;
  savedListeners = process.listeners("unhandledRejection") as Array<
    (...args: unknown[]) => void
  >;
  process.removeAllListeners("unhandledRejection");
  process.on("unhandledRejection", recordUnhandled);
  Object.values(api).forEach((fn) => fn.mockReset());
  auth.role = "owner";
  api.getChunkingStrategyCatalog.mockResolvedValue(catalog());
  api.listChunkingProfiles.mockResolvedValue(profiles([profile()]));
  api.previewChunkingProfile.mockResolvedValue(preview());
});

afterEach(() => {
  process.removeListener("unhandledRejection", recordUnhandled);
  for (const listener of savedListeners) {
    process.on("unhandledRejection", listener);
  }
});

describe("catalog states", () => {
  it("shows an error with retry for the strategy catalog", async () => {
    api.getChunkingStrategyCatalog.mockRejectedValueOnce(
      normalizeApiError({ status: 500, payload: {} }),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    fireEvent.click(await screen.findByRole("button", { name: /retry/i }));
    expect(await screen.findByLabelText("Profile Name")).toBeInTheDocument();
    expect(api.getChunkingStrategyCatalog).toHaveBeenCalledTimes(2);
  });

  it("shows an empty state when the catalog is missing", async () => {
    api.getChunkingStrategyCatalog.mockResolvedValue(null);
    renderWithProviders(<ChunkingProfilesSection />);
    expect(
      await screen.findByText("Chunking strategy catalog unavailable."),
    ).toBeInTheDocument();
  });

  it("shows the loading state while the catalog loads", () => {
    api.getChunkingStrategyCatalog.mockReturnValue(
      new Promise(() => undefined),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    expect(
      screen.getByText("Loading chunking strategy catalog..."),
    ).toBeInTheDocument();
  });

  it("treats a missing session as restricted", async () => {
    auth.role = null;
    renderWithProviders(<ChunkingProfilesSection />);
    expect(
      await screen.findByText("Chunking profiles restricted"),
    ).toBeInTheDocument();
    expect(api.getChunkingStrategyCatalog).not.toHaveBeenCalled();
  });

  it("explains that the feature is disabled and skips loading profiles", async () => {
    api.getChunkingStrategyCatalog.mockResolvedValue(
      catalog({ feature_chunking_profiles_enabled: false }),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    expect(await screen.findByText("Feature disabled")).toBeInTheDocument();
    expect(
      screen.getByText(/Chunking profiles are turned off/),
    ).toBeInTheDocument();
    expect(api.listChunkingProfiles).not.toHaveBeenCalled();
  });

  it("shows loading and error states for the profile list", async () => {
    api.listChunkingProfiles.mockReturnValue(new Promise(() => undefined));
    const first = renderWithProviders(<ChunkingProfilesSection />);
    expect(
      await screen.findByText("Loading organization profiles..."),
    ).toBeInTheDocument();
    first.unmount();

    api.listChunkingProfiles.mockRejectedValueOnce(
      normalizeApiError({ status: 500, payload: {} }),
    );
    api.listChunkingProfiles.mockResolvedValue(profiles([profile()]));
    renderWithProviders(<ChunkingProfilesSection />);
    fireEvent.click(await screen.findByRole("button", { name: /retry/i }));
    expect(await screen.findByLabelText("Profile Name")).toHaveValue(
      "Default one",
    );
  });
});

describe("profile editor", () => {
  it("marks the selected strategy and describes it when the strategy changes", async () => {
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByLabelText("Profile Name");
    expect(screen.getAllByText("Selected")).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("Strategy"), {
      target: { value: "page_aware" },
    });
    await waitFor(() =>
      expect(
        screen.getByText("Preserves page boundaries.", {
          selector: "p.mt-2",
        }),
      ).toBeInTheDocument(),
    );
  });

  it("creates the first default profile with nullable fields", async () => {
    api.listChunkingProfiles.mockResolvedValue(profiles([]));
    api.createChunkingProfile.mockResolvedValue(profile());
    renderWithProviders(<ChunkingProfilesSection />);
    expect(
      await screen.findByText("No saved chunking profiles yet."),
    ).toBeInTheDocument();
    fireEvent.change(await screen.findByLabelText("Language Hint"), {
      target: { value: "  de " },
    });
    fireEvent.change(screen.getByLabelText("Minimum Tokens"), {
      target: { value: "40" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Save default profile" }),
    );
    await waitFor(() => expect(api.createChunkingProfile).toHaveBeenCalled());
    expect(api.createChunkingProfile.mock.calls[0][0]).toMatchObject({
      name: "Organization Default",
      set_as_default: true,
      config: {
        strategy: "adaptive_hybrid",
        chunk_size_tokens: 700,
        chunk_overlap_tokens: 120,
        language: "de",
        min_tokens: 40,
      },
    });
    expect(
      await screen.findByText("Default chunking profile saved."),
    ).toBeInTheDocument();
  });

  it("sends null language and min tokens when left blank", async () => {
    api.listChunkingProfiles.mockResolvedValue(profiles([]));
    api.createChunkingProfile.mockResolvedValue(profile());
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByText("No saved chunking profiles yet.");
    fireEvent.click(
      screen.getByRole("button", { name: "Save default profile" }),
    );
    await waitFor(() => expect(api.createChunkingProfile).toHaveBeenCalled());
    expect(api.createChunkingProfile.mock.calls[0][0].config).toMatchObject({
      language: null,
      min_tokens: null,
    });
  });

  it("requires a profile name", async () => {
    renderWithProviders(<ChunkingProfilesSection />);
    const name = await screen.findByLabelText("Profile Name");
    fireEvent.change(name, { target: { value: "" } });
    fireEvent.click(
      screen.getByRole("button", { name: "Save default profile" }),
    );
    expect((await screen.findAllByRole("alert")).length).toBeGreaterThan(0);
    expect(api.updateChunkingProfile).not.toHaveBeenCalled();
  });

  it("shows save errors and the saving state", async () => {
    api.updateChunkingProfile.mockRejectedValueOnce(
      normalizeApiError({ status: 403, payload: {} }),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByLabelText("Profile Name");
    fireEvent.click(
      screen.getByRole("button", { name: "Save default profile" }),
    );
    await waitFor(() =>
      expect(
        screen.getByText(/permission|forbidden|access/i),
      ).toBeInTheDocument(),
    );

    api.updateChunkingProfile.mockReturnValue(new Promise(() => undefined));
    fireEvent.click(
      screen.getByRole("button", { name: "Save default profile" }),
    );
    expect(
      await screen.findByRole("button", { name: "Saving…" }),
    ).toBeDisabled();
  });

  it("lists existing profiles and makes another one the default", async () => {
    api.listChunkingProfiles.mockResolvedValue(
      profiles([
        profile(),
        profile({ profile_id: "p2", name: "Other", is_default: false }),
      ]),
    );
    api.setDefaultChunkingProfile.mockResolvedValue(profile());
    renderWithProviders(<ChunkingProfilesSection />);
    expect(await screen.findByText("Default")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Make default" }));
    await waitFor(() =>
      expect(api.setDefaultChunkingProfile.mock.calls[0][0]).toBe("p2"),
    );
    expect(
      await screen.findByText("Organization default profile updated."),
    ).toBeInTheDocument();
  });

  it("shows an error when making a profile default fails", async () => {
    api.listChunkingProfiles.mockResolvedValue(
      profiles([
        profile(),
        profile({ profile_id: "p2", name: "Other", is_default: false }),
      ]),
    );
    api.setDefaultChunkingProfile.mockRejectedValue(
      normalizeApiError({ status: 500, payload: {} }),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Make default" }),
    );
    await waitFor(() =>
      expect(
        document.querySelector(".border-rose-200.bg-rose-50"),
      ).not.toBeNull(),
    );
  });

  it("shows empty optional fields for a default profile without them", async () => {
    api.listChunkingProfiles.mockResolvedValue(
      profiles([
        profile({
          config: config({ language: null, min_tokens: null }),
        }),
      ]),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    await waitFor(() =>
      expect(screen.getByLabelText("Profile Name")).toHaveValue("Default one"),
    );
    expect(screen.getByLabelText("Language Hint")).toHaveValue("");
    expect(screen.getByLabelText("Minimum Tokens")).toHaveValue(null);
  });

  it("omits the strategy description for a strategy missing from the catalog", async () => {
    api.listChunkingProfiles.mockResolvedValue(
      profiles([profile({ config: config({ strategy: "retired_strategy" }) })]),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByLabelText("Profile Name");
    expect(
      screen.queryByText("Adaptive default.", { selector: "p.mt-2" }),
    ).toBeNull();
  });

  it("falls back to the catalog defaults when no profile is the default", async () => {
    api.listChunkingProfiles.mockResolvedValue(
      profiles([profile({ is_default: false, name: "Not default" })]),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    expect(await screen.findByLabelText("Profile Name")).toHaveValue(
      "Organization Default",
    );
    expect(screen.getByLabelText("Chunk Size Tokens")).toHaveValue(700);
  });
});

describe("preview", () => {
  it("shows metadata, warnings, parent chunks and reason codes", async () => {
    api.previewChunkingProfile.mockResolvedValue(
      preview({
        reason_codes: ["pdf_ocr_applied", "tables"],
        warnings: ["Chunks are small"],
        sample_chunks: [
          {
            chunk_index: 0,
            token_count: 120,
            section_path: null,
            chunk_level: 0,
            is_parent: true,
          },
          {
            chunk_index: 1,
            token_count: 80,
            section_path: "A > B",
            chunk_level: 1,
            is_parent: false,
          },
        ],
      }),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByLabelText("Profile Name");
    await userEvent.click(
      screen.getByRole("button", { name: "Preview profile" }),
    );
    expect(
      await screen.findByText("pdf_ocr_applied, tables"),
    ).toBeInTheDocument();
    expect(screen.getByText("Chunks are small")).toBeInTheDocument();
    expect(screen.getByText("No section path")).toBeInTheDocument();
    expect(screen.getByText("A > B")).toBeInTheDocument();
    expect(screen.getByText("Parent")).toBeInTheDocument();
    expect(screen.getAllByText(/Level \d/)).toHaveLength(2);
  });

  it("falls back to the configured strategy label without reason codes", async () => {
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByLabelText("Profile Name");
    await userEvent.click(
      screen.getByRole("button", { name: "Preview profile" }),
    );
    expect(await screen.findByText("Configured strategy")).toBeInTheDocument();
    expect(screen.queryByText("Warnings")).toBeNull();
  });

  it("shows preview errors and validates the sample text", async () => {
    api.previewChunkingProfile.mockRejectedValue(
      normalizeApiError({ status: 500, payload: {} }),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByLabelText("Profile Name");
    await userEvent.click(
      screen.getByRole("button", { name: "Preview profile" }),
    );
    await waitFor(() =>
      expect(
        document.querySelector(".border-rose-200.bg-rose-50"),
      ).not.toBeNull(),
    );

    fireEvent.change(screen.getByLabelText("Sample Text"), {
      target: { value: "" },
    });
    await userEvent.click(
      screen.getByRole("button", { name: "Preview profile" }),
    );
    expect(
      await screen.findByText("Add sample text to preview chunking output."),
    ).toBeInTheDocument();
  });

  it("shows the previewing state and allows changing the sample file type", async () => {
    api.previewChunkingProfile.mockReturnValue(new Promise(() => undefined));
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByLabelText("Profile Name");
    fireEvent.change(screen.getByLabelText("Sample File Type"), {
      target: { value: "pdf" },
    });
    await userEvent.click(
      screen.getByRole("button", { name: "Preview profile" }),
    );
    expect(
      await screen.findByRole("button", { name: "Previewing…" }),
    ).toBeDisabled();
    expect(api.previewChunkingProfile.mock.calls[0][0].file_type).toBe("pdf");
    const strategies = screen.getAllByRole("article");
    expect(within(strategies[1]).getByText("pdf, docx")).toBeInTheDocument();
  });
});

describe("failed mutations", () => {
  // A failed save is reported in the UI only, without an unhandled rejection.
  it("does not leak unhandled rejections when saving fails", async () => {
    api.updateChunkingProfile.mockRejectedValue(
      normalizeApiError({ status: 500, payload: {} }),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByLabelText("Profile Name");
    fireEvent.click(
      screen.getByRole("button", { name: "Save default profile" }),
    );
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(unhandled).toHaveLength(0);
  });

  it("does not leak unhandled rejections when previewing fails", async () => {
    api.previewChunkingProfile.mockRejectedValue(
      normalizeApiError({ status: 500, payload: {} }),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByLabelText("Profile Name");
    fireEvent.click(screen.getByRole("button", { name: "Preview profile" }));
    await waitFor(() =>
      expect(
        document.querySelector(".border-rose-200.bg-rose-50"),
      ).not.toBeNull(),
    );
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(unhandled).toHaveLength(0);
  });

  it("does not leak unhandled rejections when make-default fails", async () => {
    api.listChunkingProfiles.mockResolvedValue(
      profiles([
        profile(),
        profile({ profile_id: "p2", name: "Other", is_default: false }),
      ]),
    );
    api.setDefaultChunkingProfile.mockRejectedValue(
      normalizeApiError({ status: 500, payload: {} }),
    );
    renderWithProviders(<ChunkingProfilesSection />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Make default" }),
    );
    await waitFor(() =>
      expect(
        document.querySelector(".border-rose-200.bg-rose-50"),
      ).not.toBeNull(),
    );
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(unhandled).toHaveLength(0);
  });
});
