import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ChunkingProfilesSection } from "@/components/settings/ChunkingProfilesSection";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  role: "admin" as string | undefined,
  catalog: vi.fn(),
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  setDefault: vi.fn(),
  preview: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { session: m.role ? { role: m.role } : null },
  }),
}));
vi.mock("@/lib/api/chunking-profiles", () => ({
  getChunkingStrategyCatalog: () => m.catalog(),
  listChunkingProfiles: () => m.list(),
  createChunkingProfile: (body: unknown) => m.create(body),
  updateChunkingProfile: (...args: unknown[]) => m.update(...args),
  setDefaultChunkingProfile: (id: string) => m.setDefault(id),
  previewChunkingProfile: (body: unknown) => m.preview(body),
}));

const CONFIG = {
  strategy: "adaptive",
  chunk_size_tokens: 700,
  chunk_overlap_tokens: 120,
  language: null as string | null,
  min_tokens: null as number | null,
  strategy_options: {},
};
const CATALOG = {
  strategies: [
    {
      name: "adaptive",
      display_name: "Adaptive",
      description: "Picks by structure.",
      suitable_for: ["mixed", "scans"],
    },
    {
      name: "page",
      display_name: "By page",
      description: "One part per page.",
      suitable_for: ["slides"],
    },
  ],
  default_config: CONFIG,
  feature_chunking_profiles_enabled: true,
};
const profile = (over: Record<string, unknown> = {}) => ({
  profile_id: "p1",
  name: "Contracts",
  config: {
    ...CONFIG,
    strategy: "page",
    language: "de",
    min_tokens: 50,
    strategy_options: { keep: 1 },
  },
  is_default: true,
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

beforeEach(() => {
  vi.resetAllMocks();
  m.role = "admin";
  m.catalog.mockResolvedValue(CATALOG);
  m.list.mockResolvedValue({
    profiles: [
      profile(),
      profile({
        profile_id: "p2",
        name: "Old one",
        is_default: false,
        config: { ...CONFIG, strategy: "gone" },
      }),
    ],
  });
});

describe("list", () => {
  it("is for owners and admins", () => {
    m.role = undefined;
    renderWithProviders(<ChunkingProfilesSection />);
    expect(screen.getByText("Splitting restricted")).toBeInTheDocument();
    expect(m.catalog).not.toHaveBeenCalled();
  });

  it("shows profiles, the system default and the methods", async () => {
    renderWithProviders(<ChunkingProfilesSection />);
    const row = within((await screen.findByText("Contracts")).closest("tr")!);
    for (const text of ["By page", "700", "120", "Default"]) {
      expect(row.getByText(text)).toBeInTheDocument();
    }
    expect(screen.getByText("gone")).toBeInTheDocument();
    expect(
      screen.getByText(/System default: Adaptive, 700 tokens with 120/),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Picks by structure. Good for: mixed, scans."),
    ).toBeInTheDocument();
  });

  it("only explains the methods while the feature is off", async () => {
    m.catalog.mockResolvedValue({
      ...CATALOG,
      default_config: { ...CONFIG, strategy: "gone" },
      feature_chunking_profiles_enabled: false,
    });
    renderWithProviders(<ChunkingProfilesSection />);
    expect(await screen.findByText(/turned off in this/)).toBeInTheDocument();
    expect(screen.getByText(/System default: gone/)).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
    expect(
      screen.queryByRole("button", { name: "Add a way to split" }),
    ).toBeNull();
  });

  it("shows errors with retry", async () => {
    m.catalog.mockRejectedValueOnce(apiError(500, "No methods"));
    m.list.mockRejectedValueOnce(apiError(500, "No profiles"));
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByText("No methods");
    press("Retry");
    await screen.findByText("No profiles");
    press("Retry");
    expect(await screen.findByText("Contracts")).toBeInTheDocument();
  });

  it("chooses another default", async () => {
    m.setDefault.mockRejectedValueOnce(apiError(500, "Not changed"));
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByText("Old one");
    await chooseRowAction("Use as default", "Old one");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not changed");
    press("Dismiss");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    await chooseRowAction("Use as default", "Old one");
    await waitFor(() => expect(m.list).toHaveBeenCalledTimes(2));
    expect(m.setDefault).toHaveBeenLastCalledWith("p2");
  });
});

describe("form", () => {
  it("makes the first profile the default", async () => {
    m.list.mockResolvedValue({ profiles: [] });
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByText("The system default applies");
    press("Add a way to split");
    expect(screen.getByLabelText(/^Name/)).toHaveValue("Organization default");
    m.create.mockRejectedValueOnce(apiError(409, "Name is taken"));
    press("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent("Name is taken");
    type(/^Method/, "page");
    type(/^Smallest part/, "60");
    type(/^Language/, " en ");
    press("Save");
    await closed();
    expect(m.create).toHaveBeenLastCalledWith({
      name: "Organization default",
      config: { ...CONFIG, strategy: "page", min_tokens: 60, language: "en" },
      set_as_default: true,
    });
  });

  it("needs a name and numbers that fit", async () => {
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByText("Contracts");
    press("Add a way to split");
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    expect(screen.queryByText(/at most 100/)).toBeNull();
    type(/^Name/, "x".repeat(101));
    type(/^Size/, "99");
    type(/^Overlap/, "700");
    type(/^Smallest part/, "501");
    for (const text of [/at most 100/, /100 to 4000\.$/, /up to 2000/]) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
    expect(
      screen.getByText(
        "Enter a whole number from 1 to 500, or leave it empty.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Split the text" }),
    ).toBeDisabled();
    type(/^Name/, "Fine");
    type(/^Size/, "800");
    type(/^Smallest part/, "");
    expect(save).toBeEnabled();
    expect(
      screen.getByRole("checkbox", { name: "Use for new documents" }),
    ).not.toBeChecked();
    fireEvent.click(
      screen.getByRole("checkbox", { name: "Use for new documents" }),
    );
    fireEvent.click(save);
    await closed();
    expect(m.create).toHaveBeenCalledWith(
      expect.objectContaining({ name: "Fine", set_as_default: true }),
    );
  });

  it("keeps what the form does not show", async () => {
    renderWithProviders(<ChunkingProfilesSection />);
    await screen.findByText("Contracts");
    // The default has one action, so its button "Edit" is always there.
    await openRowMenu("Old one");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[1]);
    expect(screen.getByLabelText(/^Method/)).toHaveValue("gone");
    press("Cancel");
    await closed();
    fireEvent.click(screen.getByText("Contracts"));
    expect(
      screen.getByRole("checkbox", { name: "Use for new documents" }),
    ).toBeDisabled();
    type(/^Size/, "900");
    press("Save");
    await closed();
    expect(m.update).toHaveBeenCalledWith("p1", {
      name: "Contracts",
      config: { ...profile().config, chunk_size_tokens: 900 },
      set_as_default: true,
    });
  });

  it("tries the values on a text", async () => {
    m.preview.mockRejectedValueOnce(apiError(500, "No preview"));
    m.preview.mockResolvedValueOnce({
      strategy_used: "page",
      chunk_count: 2,
      avg_tokens: 153.5,
      max_tokens: 210,
      reason_codes: [],
      warnings: ["Very short text"],
      sample_chunks: [
        {
          chunk_index: 0,
          chunk_level: 0,
          token_count: 180,
          section_path: "Handbook > Intro",
          is_parent: true,
        },
        {
          chunk_index: 1,
          chunk_level: 1,
          token_count: 90,
          section_path: null,
          is_parent: false,
        },
      ],
    });
    renderWithProviders(<ChunkingProfilesSection />);
    fireEvent.click(await screen.findByText("Contracts"));
    const run = () => screen.getByRole("button", { name: "Split the text" });
    type(/^Text/, "x".repeat(20_001));
    expect(screen.getByText(/at most 20,?000/)).toBeInTheDocument();
    expect(run()).toBeDisabled();
    type(/^Text/, "Hello");
    type(/^Treat it as/, "pdf");
    fireEvent.click(run());
    expect(await screen.findByRole("alert")).toHaveTextContent("No preview");
    fireEvent.click(run());
    const result = within(await screen.findByRole("status"));
    for (const text of [
      "153.5",
      "As chosen above",
      "Very short text",
      "Handbook > Intro",
      "Part 1, 180 tokens, level 0, holds smaller parts",
      "Without a heading",
      "Part 2, 90 tokens, level 1",
    ]) {
      expect(result.getByText(text)).toBeInTheDocument();
    }
    expect(m.preview).toHaveBeenLastCalledWith({
      config: profile().config,
      sample_text: "Hello",
      file_type: "pdf",
    });
  });
});
