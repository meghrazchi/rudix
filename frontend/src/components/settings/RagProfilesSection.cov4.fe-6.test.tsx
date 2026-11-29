import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  archiveRagProfile: vi.fn(),
  createRagProfile: vi.fn(),
  listRagProfileVersions: vi.fn(),
  listRagProfiles: vi.fn(),
  rollbackRagProfile: vi.fn(),
  setDefaultRagProfile: vi.fn(),
  unarchiveRagProfile: vi.fn(),
  updateRagProfile: vi.fn(),
}));
const auth = vi.hoisted(() => ({ role: "admin" as string | null }));

vi.mock("@/lib/api/rag-profiles", () => ({
  archiveRagProfile: (...a: unknown[]) => api.archiveRagProfile(...a),
  createRagProfile: (...a: unknown[]) => api.createRagProfile(...a),
  listRagProfileVersions: (...a: unknown[]) => api.listRagProfileVersions(...a),
  listRagProfiles: (...a: unknown[]) => api.listRagProfiles(...a),
  rollbackRagProfile: (...a: unknown[]) => api.rollbackRagProfile(...a),
  setDefaultRagProfile: (...a: unknown[]) => api.setDefaultRagProfile(...a),
  unarchiveRagProfile: (...a: unknown[]) => api.unarchiveRagProfile(...a),
  updateRagProfile: (...a: unknown[]) => api.updateRagProfile(...a),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: auth.role ? { role: auth.role } : null,
    },
  }),
}));

import {
  ProfileCard,
  RagProfilesSection,
} from "@/components/settings/RagProfilesSection";
import type { RagProfileResponse } from "@/lib/api/rag-profiles";
import { renderWithProviders } from "@/test/render";

function profile(over: Record<string, unknown> = {}) {
  return {
    profile_id: "p1",
    organization_id: "org-1",
    name: "Support answers",
    description: null,
    config: {},
    is_default: false,
    is_archived: false,
    version: 2,
    created_by_id: null,
    updated_by_id: null,
    created_at: "2026-06-01T08:00:00Z",
    updated_at: "2026-06-01T08:00:00Z",
    ...over,
  };
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  auth.role = "admin";
});

describe("RagProfilesSection partial server data", () => {
  it("treats a history response without items as empty", async () => {
    api.listRagProfiles.mockResolvedValue({ items: [profile()], total: 1 });
    api.listRagProfileVersions.mockResolvedValue({ total: 0 });
    renderWithProviders(<RagProfilesSection />);

    fireEvent.click(await screen.findByTitle("Version history"));

    expect(
      await screen.findByText("No version snapshots found."),
    ).toBeInTheDocument();
  });
});

describe("ProfileCard permissions", () => {
  it("offers no actions or history to a non-admin", () => {
    renderWithProviders(
      <ProfileCard
        profile={profile() as unknown as RagProfileResponse}
        isAdmin={false}
        onEdit={vi.fn()}
      />,
    );

    expect(screen.getByText("Support answers")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    expect(api.listRagProfileVersions).not.toHaveBeenCalled();
  });
});
